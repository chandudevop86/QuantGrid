from __future__ import annotations

import copy
import json
import os
import sqlite3
import threading
import time
from collections import Counter, defaultdict, OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DB_FILE: Path | str = Path(os.getenv("RECOMMENDATION_DB_FILE", DATA_DIR / "recommendations.sqlite3"))
_MEMORY_CONNECTION: sqlite3.Connection | None = None

_METRICS_CACHE_TTL_SECONDS = 60.0
_METRICS_CACHE_MAX_ENTRIES = 128
_METRICS_CACHE_LOCK = threading.RLock()
_METRICS_CACHE_LOCK_STRIPES = tuple(threading.Lock() for _ in range(16))
_METRICS_CACHE_GENERATION = 0
_METRICS_CACHE: OrderedDict[
    tuple[str, int], tuple[float, dict[str, Any]]
] = OrderedDict()


def _invalidate_recommendation_metrics_cache() -> None:
    global _METRICS_CACHE_GENERATION
    with _METRICS_CACHE_LOCK:
        _METRICS_CACHE_GENERATION += 1
        _METRICS_CACHE.clear()


def _recommendation_metrics_cache_key(limit: int) -> tuple[str, int]:
    if str(DB_FILE) == ":memory:":
        database_path = ":memory:"
    else:
        database_path = str(Path(DB_FILE).expanduser().resolve())
    return database_path, limit


@dataclass(frozen=True, slots=True)
class RecommendationMetrics:
    total_recommendations: int
    precision: float
    recall: float
    false_positives: int
    false_negatives: int
    win_rate: float
    profit_factor: float
    expectancy: float
    max_drawdown: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_recommendations": self.total_recommendations,
            "precision": self.precision,
            "recall": self.recall,
            "false_positives": self.false_positives,
            "false_negatives": self.false_negatives,
            "win_rate": self.win_rate,
            "profit_factor": self.profit_factor,
            "expectancy": self.expectancy,
            "max_drawdown": self.max_drawdown,
        }


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    global _MEMORY_CONNECTION
    if str(DB_FILE) == ":memory:":
        if _MEMORY_CONNECTION is None:
            _MEMORY_CONNECTION = sqlite3.connect(":memory:", timeout=30)
            _MEMORY_CONNECTION.row_factory = sqlite3.Row
        return _MEMORY_CONNECTION
    db_file = Path(DB_FILE)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_file, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


def init_recommendation_store() -> None:
    with _connect() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS recommendations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                decision_id TEXT NOT NULL UNIQUE,
                symbol TEXT NOT NULL,
                recommendation TEXT NOT NULL,
                confidence INTEGER NOT NULL,
                market_bias TEXT NOT NULL,
                risk_level TEXT,
                data_status TEXT,
                invalidation_level TEXT,
                payload_json TEXT NOT NULL,
                outcome TEXT,
                pnl REAL DEFAULT 0,
                actual_direction TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


def record_recommendation(symbol: str, decision: Any, payload: dict[str, Any] | None = None, decision_id: str | None = None) -> dict[str, Any]:
    row = {
        "decision_id": decision_id or f"REC-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}",
        "symbol": symbol.upper(),
        "recommendation": str(getattr(decision, "trade_recommendation", "")),
        "confidence": int(getattr(decision, "confidence", 0)),
        "market_bias": str(getattr(decision, "market_bias", "Neutral")),
        "risk_level": str(getattr(decision, "risk_level", "")),
        "data_status": str(getattr(decision, "data_status", "")),
        "invalidation_level": str(getattr(decision, "invalidation_level", "")),
        "payload_json": json.dumps(payload or (decision.to_dict() if hasattr(decision, "to_dict") else {}), sort_keys=True),
        "created_at": utc_now(),
        "updated_at": utc_now(),
    }
    try:
        init_recommendation_store()
        with _connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO recommendations
                (decision_id, symbol, recommendation, confidence, market_bias, risk_level, data_status, invalidation_level, payload_json, created_at, updated_at)
                VALUES (:decision_id, :symbol, :recommendation, :confidence, :market_bias, :risk_level, :data_status, :invalidation_level, :payload_json, :created_at, :updated_at)
                """,
                row,
            )
    except sqlite3.Error as exc:
        row["persistence_error"] = str(exc)
    return row


def record_recommendation_outcome(
    decision_id: str,
    *,
    outcome: str,
    pnl: float = 0.0,
    actual_direction: str | None = None,
) -> dict[str, Any]:
    init_recommendation_store()
    with _connect() as connection:
        cursor = connection.execute(
            """
            UPDATE recommendations
            SET outcome = ?, pnl = ?, actual_direction = ?, updated_at = ?
            WHERE decision_id = ?
            """,
            (outcome, float(pnl), actual_direction, utc_now(), decision_id),
        )
        updated_rows = cursor.rowcount
        row = connection.execute("SELECT * FROM recommendations WHERE decision_id = ?", (decision_id,)).fetchone()
    result = dict(row) if row else {}
    if updated_rows > 0:
        _invalidate_recommendation_metrics_cache()
    if result:
        result["trade_review"] = review_recommendation_outcome(result)
    return result


def review_recommendation_outcome(row: dict[str, Any]) -> dict[str, Any]:
    payload = _payload_from_row(row)
    final_decision = _final_decision_from_payload(payload)
    pnl = float(row.get("pnl") or 0.0)
    outcome = str(row.get("outcome") or "").upper()
    rr = float(final_decision.get("risk_reward_ratio") or 0.0)
    recommendation = str(row.get("recommendation") or "")
    won = outcome in {"WIN", "TARGET", "PROFIT"} or pnl > 0
    lost = outcome in {"LOSS", "STOP", "FAILED"} or pnl < 0
    should_have_skipped = bool(lost and (rr < 1.5 or final_decision.get("trade_quality") in {"Poor", "Skip", "Average"}))
    return {
        "entry_review": "Good" if won else "Needs review" if recommendation in {"Buy CE", "Buy PE"} else "Skipped",
        "stop_review": "Correct" if lost and rr >= 1.5 else "Review stop distance" if lost else "Not tested",
        "target_review": "Realistic" if won and rr >= 1.5 else "Review target realism" if lost else "Not tested",
        "exit_review": "Outcome recorded; compare exit timing with target/stop in journal.",
        "should_have_been_skipped": should_have_skipped,
        "improvement": "Skip similar setups until confluence and RR improve." if should_have_skipped else "Keep collecting paper outcomes for this setup.",
    }


def _list_recommendations_or_raise(limit: int = 500) -> list[dict[str, Any]]:
    """Read recommendations and propagate database errors to the caller."""
    init_recommendation_store()
    with _connect() as connection:
        rows = connection.execute(
            "SELECT * FROM recommendations ORDER BY created_at DESC, id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    return [dict(row) for row in rows]


def list_recommendations(limit: int = 500) -> list[dict[str, Any]]:
    try:
        return _list_recommendations_or_raise(limit)
    except sqlite3.Error:
        return []


def recommendation_metrics(limit: int = 500) -> dict[str, Any]:
    """Return a thread-safe, process-local cached analytics snapshot.

    New recommendation inserts become visible when the 60-second TTL expires.
    Outcome updates invalidate this process's cache immediately.
    Failed database reads are propagated and are never cached.
    """
    normalized_limit = max(0, int(limit))
    cache_key = _recommendation_metrics_cache_key(normalized_limit)
    stripe = _METRICS_CACHE_LOCK_STRIPES[hash(cache_key) % len(_METRICS_CACHE_LOCK_STRIPES)]

    # Serialize refreshes for this key (or a colliding stripe), but do not
    # hold the shared cache lock while querying SQLite or parsing payloads.
    with stripe:
        now = time.monotonic()
        with _METRICS_CACHE_LOCK:
            cached = _METRICS_CACHE.get(cache_key)
            if cached is not None:
                created_at, metrics = cached
                if now - created_at < _METRICS_CACHE_TTL_SECONDS:
                    _METRICS_CACHE.move_to_end(cache_key)
                    return copy.deepcopy(metrics)
                _METRICS_CACHE.pop(cache_key, None)

            generation = _METRICS_CACHE_GENERATION

        # Any database error propagates. No failed result enters the cache.
        metrics = _calculate_recommendation_metrics(normalized_limit)
        snapshot = copy.deepcopy(metrics)

        with _METRICS_CACHE_LOCK:
            # Do not repopulate the cache if a write invalidated it while
            # this calculation was running.
            if generation == _METRICS_CACHE_GENERATION:
                _METRICS_CACHE[cache_key] = (
                    time.monotonic(),
                    snapshot,
                )
                _METRICS_CACHE.move_to_end(cache_key)

                while len(_METRICS_CACHE) > _METRICS_CACHE_MAX_ENTRIES:
                    _METRICS_CACHE.popitem(last=False)

        return copy.deepcopy(metrics)


def _calculate_recommendation_metrics(limit: int = 500) -> dict[str, Any]:
    rows = _list_recommendations_or_raise(limit)
    closed = [row for row in rows if row.get("outcome")]
    trade_rows = [row for row in closed if row.get("recommendation") in {"Buy CE", "Buy PE"}]
    wins = [row for row in trade_rows if str(row.get("outcome")).upper() in {"WIN", "TARGET", "PROFIT"} or float(row.get("pnl") or 0) > 0]
    losses = [row for row in trade_rows if str(row.get("outcome")).upper() in {"LOSS", "STOP", "FAILED"} or float(row.get("pnl") or 0) < 0]
    false_positives = len(losses)
    missed = [
        row for row in closed
        if row.get("recommendation") == "No Trade" and str(row.get("actual_direction") or "").upper() in {"BULLISH", "BEARISH"}
    ]
    gross_profit = sum(max(0.0, float(row.get("pnl") or 0.0)) for row in trade_rows)
    gross_loss = abs(sum(min(0.0, float(row.get("pnl") or 0.0)) for row in trade_rows))
    pnls = [float(row.get("pnl") or 0.0) for row in trade_rows]
    base_metrics = RecommendationMetrics(
        total_recommendations=len(rows),
        precision=round(len(wins) / max(len(trade_rows), 1), 4),
        recall=round(len(wins) / max(len(wins) + len(missed), 1), 4),
        false_positives=false_positives,
        false_negatives=len(missed),
        win_rate=round(len(wins) / max(len(trade_rows), 1), 4),
        profit_factor=round(gross_profit / gross_loss, 4) if gross_loss else round(gross_profit, 4),
        expectancy=round(sum(pnls) / max(len(pnls), 1), 2),
        max_drawdown=_max_drawdown(pnls),
    )
    metrics = base_metrics.to_dict()
    payloads = [_payload_from_row(row) for row in rows]
    final_decisions = [_final_decision_from_payload(payload) for payload in payloads]
    recommendations = [str(row.get("recommendation") or "") for row in rows]
    block_reason_frequency: Counter[str] = Counter()
    rr_values: list[float] = []
    quality_rows: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    setup_rows: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    confidence_rows: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    strategy_rows: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    regime_rows: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)

    for row, payload, final_decision in zip(rows, payloads, final_decisions, strict=False):
        gate = ((payload.get("factors") or {}).get("high_probability_trade_engine") or {}).get("paper_trade_gate") or {}
        block_reasons = list(final_decision.get("block_reasons") or [])
        block_reasons.extend(gate.get("reasons") or [])
        block_reason_frequency.update(_clean_reasons(block_reasons))
        rr = final_decision.get("risk_reward_ratio")
        if rr is not None:
            rr_values.append(float(rr or 0.0))
        quality = str(final_decision.get("trade_quality") or "Unknown")
        setup = _setup_type(payload, final_decision, row)
        if row.get("outcome"):
            quality_rows[quality].append(row)
            setup_rows[setup].append(row)
            confidence_rows[_confidence_bucket(int(row.get("confidence") or final_decision.get("confidence_score") or 0))].append(row)
            strategy_rows[_strategy_type(payload, final_decision)].append(row)
            regime_rows[_regime_type(payload)].append(row)

    blocked_trades = sum(1 for payload, final_decision in zip(payloads, final_decisions, strict=False) if _is_blocked(payload, final_decision))
    setup_pnl = {setup: sum(float(row.get("pnl") or 0.0) for row in setup_group) for setup, setup_group in setup_rows.items()}
    metrics.update(
        {
            "buy_ce_count": recommendations.count("Buy CE"),
            "buy_pe_count": recommendations.count("Buy PE"),
            "no_trade_count": recommendations.count("No Trade"),
            "skipped_trades": recommendations.count("No Trade"),
            "blocked_trades": blocked_trades,
            "executed_trades": len(trade_rows),
            "won_trades": len(wins),
            "lost_trades": len(losses),
            "block_reason_frequency": dict(block_reason_frequency),
            "confidence_vs_win_rate": {bucket: _win_rate(group) for bucket, group in confidence_rows.items()},
            "win_rate_by_trade_quality": {quality: _win_rate(group) for quality, group in quality_rows.items()},
            "win_rate_by_setup_type": {setup: _win_rate(group) for setup, group in setup_rows.items()},
            "strategy_vs_outcome": {strategy: _win_rate(group) for strategy, group in strategy_rows.items()},
            "regime_vs_outcome": {regime: _win_rate(group) for regime, group in regime_rows.items()},
            "average_rr": round(sum(rr_values) / max(len(rr_values), 1), 2),
            "best_setup": max(setup_pnl, key=setup_pnl.get) if setup_pnl else None,
            "worst_setup": min(setup_pnl, key=setup_pnl.get) if setup_pnl else None,
            "best_strategy": max({strategy: sum(float(row.get("pnl") or 0.0) for row in group) for strategy, group in strategy_rows.items()}, key=lambda key: sum(float(row.get("pnl") or 0.0) for row in strategy_rows[key])) if strategy_rows else None,
            "worst_strategy": min({strategy: sum(float(row.get("pnl") or 0.0) for row in group) for strategy, group in strategy_rows.items()}, key=lambda key: sum(float(row.get("pnl") or 0.0) for row in strategy_rows[key])) if strategy_rows else None,
        }
    )
    return metrics


def _payload_from_row(row: dict[str, Any]) -> dict[str, Any]:
    try:
        return json.loads(str(row.get("payload_json") or "{}"))
    except json.JSONDecodeError:
        return {}


def _final_decision_from_payload(payload: dict[str, Any]) -> dict[str, Any]:
    factors = payload.get("factors") or {}
    return factors.get("final_decision") or payload.get("final_decision") or {}


def _clean_reasons(reasons: list[Any]) -> list[str]:
    return [str(reason).strip() for reason in reasons if str(reason or "").strip()]


def _is_blocked(payload: dict[str, Any], final_decision: dict[str, Any]) -> bool:
    gate = ((payload.get("factors") or {}).get("high_probability_trade_engine") or {}).get("paper_trade_gate") or {}
    return bool(final_decision.get("block_reasons") or gate.get("allowed") is False)


def _setup_type(payload: dict[str, Any], final_decision: dict[str, Any], row: dict[str, Any]) -> str:
    checklist = (payload.get("factors") or {}).get("checklist") or {}
    price_action = checklist.get("price_action") or {}
    return str(price_action.get("pattern") or final_decision.get("trade_decision") or row.get("recommendation") or "Unknown")


def _strategy_type(payload: dict[str, Any], final_decision: dict[str, Any]) -> str:
    factors = payload.get("factors") or {}
    selection = factors.get("strategy_selection") or final_decision.get("strategy_selection") or {}
    return str(final_decision.get("selected_strategy") or final_decision.get("strategy") or selection.get("selected_strategy") or "unknown")


def _regime_type(payload: dict[str, Any]) -> str:
    factors = payload.get("factors") or {}
    checklist = factors.get("checklist") or {}
    regime = checklist.get("market_regime") or factors.get("market_regime") or {}
    return str(regime.get("market_regime") or regime.get("regime") or "unknown")


def _win_rate(rows: list[dict[str, Any]]) -> float:
    trade_rows = [row for row in rows if row.get("recommendation") in {"Buy CE", "Buy PE"}]
    wins = [
        row for row in trade_rows
        if str(row.get("outcome")).upper() in {"WIN", "TARGET", "PROFIT"} or float(row.get("pnl") or 0.0) > 0
    ]
    return round(len(wins) / max(len(trade_rows), 1), 4)


def _confidence_bucket(confidence: int) -> str:
    if confidence >= 85:
        return "85-100"
    if confidence >= 70:
        return "70-84"
    if confidence >= 55:
        return "55-69"
    return "0-54"


def _max_drawdown(pnls: list[float]) -> float:
    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    for pnl in pnls:
        equity += pnl
        peak = max(peak, equity)
        max_dd = min(max_dd, equity - peak)
    return round(abs(max_dd), 2)
