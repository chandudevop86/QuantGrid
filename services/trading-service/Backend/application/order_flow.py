"""Pure, read-only order-flow analytics. Never submits or authorizes orders."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import math
from datetime import datetime, timezone
from statistics import median


@dataclass(frozen=True)
class DepthLevel:
    price: float
    quantity: float


@dataclass(frozen=True)
class OrderFlowSnapshot:
    timestamp: datetime
    bids: tuple[DepthLevel, ...]
    asks: tuple[DepthLevel, ...]


def _levels(values: Iterable[dict], side: str, max_levels: int) -> tuple[DepthLevel, ...]:
    try:
        iterator = iter(values)
    except TypeError as exc:
        raise ValueError(f"invalid_{side}_depth_rows") from exc
    parsed = []
    for index, row in enumerate(iterator):
        if index >= max_levels:
            raise ValueError("depth_level_limit_exceeded")
        if not isinstance(row, Mapping):
            raise ValueError(f"invalid_{side}_depth_level")
        try:
            price = float(row.get("price", 0))
            quantity = float(row.get("quantity", row.get("qty", 0)))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"invalid_{side}_depth_level") from exc
        if not math.isfinite(price) or not math.isfinite(quantity) or price <= 0 or quantity < 0:
            raise ValueError(f"invalid_{side}_depth_level")
        parsed.append(DepthLevel(price, quantity))
    if not parsed:
        raise ValueError(f"missing_{side}_depth")
    return tuple(parsed)


def normalize_depth(*, timestamp: datetime, bids: Iterable[dict], asks: Iterable[dict],
                    now: datetime | None = None, max_age_seconds: float = 5.0,
                    max_levels: int = 20) -> OrderFlowSnapshot:
    """Validate a depth snapshot; reject naive, future, stale and incomplete feeds."""
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("depth_timestamp_timezone_required")
    if (type(max_age_seconds) not in (int, float) or not math.isfinite(max_age_seconds)
            or max_age_seconds <= 0 or type(max_levels) is not int or not 1 <= max_levels <= 100):
        raise ValueError("invalid_depth_validation_limits")
    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None or clock.utcoffset() is None:
        raise ValueError("clock_timezone_required")
    age = (clock - timestamp).total_seconds()
    if age < -0.5:
        raise ValueError("depth_timestamp_in_future")
    if age > max_age_seconds:
        raise ValueError("depth_snapshot_stale")
    bid_levels = _levels(bids, "bid", max_levels)
    ask_levels = _levels(asks, "ask", max_levels)
    if not bid_levels or not ask_levels:
        raise ValueError("incomplete_depth_snapshot")
    if any(a.price <= b.price for a, b in zip(bid_levels, bid_levels[1:])):
        raise ValueError("bids_not_descending")
    if any(a.price >= b.price for a, b in zip(ask_levels, ask_levels[1:])):
        raise ValueError("asks_not_ascending")
    if bid_levels[0].price >= ask_levels[0].price:
        raise ValueError("crossed_or_locked_book")
    return OrderFlowSnapshot(timestamp, bid_levels, ask_levels)


def order_book_imbalance(snapshot: OrderFlowSnapshot, *, levels: int = 5) -> float:
    if type(levels) is not int or not 1 <= levels <= 100:
        raise ValueError("levels_must_be_integer_between_1_and_100")
    bid = sum(x.quantity for x in snapshot.bids[:levels])
    ask = sum(x.quantity for x in snapshot.asks[:levels])
    total = bid + ask
    return 0.0 if total == 0 else (bid - ask) / total


def liquidity_walls(snapshot: OrderFlowSnapshot, *, side: str, multiple: float = 3.0,
                    levels: int = 10) -> list[dict]:
    """Flag unusually large displayed levels; a wall is not proof of intent."""
    if (side not in {"bid", "ask"} or not math.isfinite(multiple) or multiple <= 1
            or type(levels) is not int or not 1 <= levels <= 100):
        raise ValueError("invalid_wall_parameters")
    book = snapshot.bids if side == "bid" else snapshot.asks
    sample = [x.quantity for x in book[:levels] if x.quantity > 0]
    if not sample:
        return []
    baseline = median(sample)
    if baseline <= 0:
        return []
    return [{"price": x.price, "quantity": x.quantity, "multiple": x.quantity / baseline}
            for x in book[:levels] if x.quantity >= baseline * multiple]


def compare_depth_snapshots(previous: OrderFlowSnapshot, current: OrderFlowSnapshot) -> dict:
    """Describe displayed quantity reductions at matching prices; not proof of cancellation."""
    for label, snapshot in (("previous", previous), ("current", current)):
        stamp = snapshot.timestamp
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError(f"{label}_snapshot_timestamp_timezone_required")
    if current.timestamp <= previous.timestamp:
        raise ValueError("current_snapshot_timestamp_must_be_later")
    def index(levels):
        return {x.price: x.quantity for x in levels}
    result = {}
    for name, old, new in (("bid", previous.bids, current.bids), ("ask", previous.asks, current.asks)):
        before, after = index(old), index(new)
        reductions = []
        for price in before.keys() & after.keys():
            if before[price] > 0 and after[price] < before[price]:
                reductions.append({"price": price, "previous": before[price], "current": after[price],
                                   "reduction_ratio": (before[price] - after[price]) / before[price]})
        result[name] = reductions
    result["interpretation"] = "displayed_liquidity_reduction_only"
    return result


def classify_order_flow(snapshot: OrderFlowSnapshot, *, imbalance_threshold: float = 0.20) -> dict:
    if not math.isfinite(imbalance_threshold) or not 0 < imbalance_threshold < 1:
        raise ValueError("invalid_imbalance_threshold")
    imbalance = order_book_imbalance(snapshot)
    bias = "bullish_depth_bias" if imbalance >= imbalance_threshold else (
        "bearish_depth_bias" if imbalance <= -imbalance_threshold else "balanced")
    return {
        "bias": bias,
        "imbalance": round(imbalance, 4),
        "bid_walls": liquidity_walls(snapshot, side="bid"),
        "ask_walls": liquidity_walls(snapshot, side="ask"),
        "trade_signal": "NO_TRADE",
        "execution_mode": "paper",
        "limitations": [
            "Displayed depth is not executed volume or participant identity.",
            "Absorption requires time-aligned executed trades and price response.",
            "Spoofing cannot be concluded from snapshots; reductions are alerts only.",
        ],
    }
