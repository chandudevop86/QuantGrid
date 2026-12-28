from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from Backend.application.order_flow import (
    classify_order_flow,
    compare_depth_snapshots,
    liquidity_walls,
    normalize_depth,
    order_book_imbalance,
)

NOW = datetime(2026, 12, 27, 10, 0, tzinfo=timezone.utc)


def book(ts=NOW, bid_qty=(100, 80, 60), ask_qty=(40, 30, 20)):
    bids = [{"price": 100 - i, "quantity": q} for i, q in enumerate(bid_qty)]
    asks = [{"price": 101 + i, "quantity": q} for i, q in enumerate(ask_qty)]
    return normalize_depth(timestamp=ts, bids=bids, asks=asks, now=NOW)


def test_imbalance_uses_aggregated_depth():
    snapshot = book()
    assert order_book_imbalance(snapshot, levels=1) == pytest.approx((100 - 40) / 140)


def test_stale_depth_is_rejected():
    with pytest.raises(ValueError, match="depth_snapshot_stale"):
        book(ts=NOW - timedelta(seconds=6))


def test_future_depth_is_rejected():
    with pytest.raises(ValueError, match="depth_timestamp_in_future"):
        book(ts=NOW + timedelta(seconds=2))


def test_naive_timestamp_is_rejected():
    with pytest.raises(ValueError, match="timezone_required"):
        book(ts=datetime(2026, 12, 27, 10, 0))


def test_bid_levels_must_be_descending():
    with pytest.raises(ValueError, match="bids_not_descending"):
        normalize_depth(timestamp=NOW,
                        bids=[{"price": 99, "quantity": 10}, {"price": 100, "quantity": 8}],
                        asks=[{"price": 101, "quantity": 10}, {"price": 102, "quantity": 8}],
                        now=NOW)


def test_ask_levels_must_be_ascending():
    with pytest.raises(ValueError, match="asks_not_ascending"):
        normalize_depth(timestamp=NOW,
                        bids=[{"price": 100, "quantity": 10}, {"price": 99, "quantity": 8}],
                        asks=[{"price": 102, "quantity": 10}, {"price": 101, "quantity": 8}],
                        now=NOW)


def test_crossed_book_is_rejected():
    with pytest.raises(ValueError, match="crossed_or_locked_book"):
        normalize_depth(timestamp=NOW, bids=[{"price": 101, "quantity": 10}],
                        asks=[{"price": 101, "quantity": 10}], now=NOW)


def test_large_displayed_level_is_flagged_not_assumed_institutional():
    snapshot = book(bid_qty=(300, 80, 60))
    walls = liquidity_walls(snapshot, side="bid", multiple=3)
    assert walls and walls[0]["price"] == 100


def test_snapshot_comparison_reports_reduction_not_spoofing():
    before = book()
    after = replace(book(bid_qty=(50, 80, 60)), timestamp=NOW + timedelta(seconds=1))
    result = compare_depth_snapshots(before, after)
    assert result["bid"][0]["reduction_ratio"] == pytest.approx(0.5)
    assert result["interpretation"] == "displayed_liquidity_reduction_only"


def test_analytics_never_emits_trade_signal():
    result = classify_order_flow(book())
    assert result["trade_signal"] == "NO_TRADE"
    assert result["execution_mode"] == "paper"


def test_depth_level_limit_is_enforced_before_processing_unbounded_input():
    bids = [{"price": 100 - i, "quantity": 1} for i in range(3)]
    asks = [{"price": 101 + i, "quantity": 1} for i in range(3)]
    with pytest.raises(ValueError, match="depth_level_limit_exceeded"):
        normalize_depth(timestamp=NOW, bids=bids, asks=asks, now=NOW, max_levels=2)


@pytest.mark.parametrize("levels", [0, -1, 1.5, True])
def test_imbalance_level_count_must_be_a_bounded_integer(levels):
    with pytest.raises(ValueError, match="levels_must_be_integer"):
        order_book_imbalance(book(), levels=levels)


@pytest.mark.parametrize("max_levels", [0, -1, 1.5, True, 101])
def test_max_depth_levels_must_be_a_bounded_integer(max_levels):
    with pytest.raises(ValueError, match="invalid_depth_validation_limits"):
        normalize_depth(timestamp=NOW, bids=[{"price": 100, "quantity": 1}],
                        asks=[{"price": 101, "quantity": 1}], now=NOW,
                        max_levels=max_levels)


@pytest.mark.parametrize("offset", [0, -1])
def test_snapshot_comparison_rejects_equal_or_out_of_order_timestamps(offset):
    previous = book()
    current = replace(book(bid_qty=(50, 80, 60)), timestamp=NOW + timedelta(seconds=offset))
    with pytest.raises(ValueError, match="current_snapshot_timestamp_must_be_later"):
        compare_depth_snapshots(previous, current)


def test_snapshot_comparison_rejects_naive_timestamps():
    previous = book()
    current = replace(book(), timestamp=datetime(2026, 12, 27, 10, 1))
    with pytest.raises(ValueError, match="current_snapshot_timestamp_timezone_required"):
        compare_depth_snapshots(previous, current)


@pytest.mark.parametrize("bad_rows", [[None], ["not-a-depth-row"], [{"price": object(), "quantity": 1}]])
def test_malformed_depth_rows_raise_controlled_value_error(bad_rows):
    with pytest.raises(ValueError, match="invalid_bid_depth"):
        normalize_depth(timestamp=NOW, bids=bad_rows,
                        asks=[{"price": 101, "quantity": 1}], now=NOW)


def test_non_iterable_depth_rows_raise_controlled_value_error():
    with pytest.raises(ValueError, match="invalid_bid_depth_rows"):
        normalize_depth(timestamp=NOW, bids=None,
                        asks=[{"price": 101, "quantity": 1}], now=NOW)
