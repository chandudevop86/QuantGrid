from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from Backend.application.candle_validation import CandleValidationSettings
from Backend.application.market_data_readiness import stored_market_data_readiness


IST = ZoneInfo("Asia/Kolkata")


def test_holiday_accepts_latest_completed_session_candle():
    settings = CandleValidationSettings(holidays={"2026-10-20"})
    now = datetime(2026, 10, 20, 12, 0, tzinfo=IST)
    latest = datetime(2026, 10, 19, 15, 29, tzinfo=IST)

    result = stored_market_data_readiness(latest, now=now, settings=settings)

    assert result["healthy"] is True
    assert result["execution_fresh"] is False
    assert result["market_status"] == "HOLIDAY"
    assert result["reason"] == "completed_session_current"


def test_holiday_rejects_old_completed_session_data():
    settings = CandleValidationSettings(holidays={"2026-10-20"})
    now = datetime(2026, 10, 20, 12, 0, tzinfo=IST)
    latest = datetime(2026, 10, 16, 15, 29, tzinfo=IST)

    result = stored_market_data_readiness(latest, now=now, settings=settings)

    assert result["healthy"] is False
    assert result["execution_fresh"] is False
    assert result["reason"] == "completed_session_stale"


def test_after_close_requires_current_sessions_final_candle():
    settings = CandleValidationSettings(holidays=set())
    now = datetime(2026, 10, 19, 16, 0, tzinfo=IST)
    latest = datetime(2026, 10, 19, 15, 29, tzinfo=IST)

    result = stored_market_data_readiness(latest, now=now, settings=settings)

    assert result["healthy"] is True
    assert result["market_status"] == "MARKET CLOSED"
    assert result["execution_fresh"] is False


def test_live_session_requires_recent_candle_for_execution():
    settings = CandleValidationSettings(
        holidays=set(),
        reject_after_seconds=300,
        delayed_feed_tolerance_seconds=60,
    )
    now = datetime(2026, 10, 19, 10, 0, tzinfo=IST)
    latest = now - timedelta(minutes=7)

    result = stored_market_data_readiness(latest, now=now, settings=settings)

    assert result["healthy"] is False
    assert result["execution_fresh"] is False
    assert result["market_status"] == "LIVE MARKET"
    assert result["reason"] == "live_feed_stale"


def test_live_session_accepts_recent_candle_for_execution():
    settings = CandleValidationSettings(
        holidays=set(),
        reject_after_seconds=300,
        delayed_feed_tolerance_seconds=60,
    )
    now = datetime(2026, 10, 19, 10, 0, tzinfo=IST)
    latest = now - timedelta(seconds=90)

    result = stored_market_data_readiness(latest, now=now, settings=settings)

    assert result["healthy"] is True
    assert result["execution_fresh"] is True
    assert result["reason"] == "live_feed_fresh"


def test_exact_close_disables_execution_and_requires_final_candle():
    settings = CandleValidationSettings(holidays=set())
    close = datetime(2026, 12, 9, 15, 30, tzinfo=IST)
    final = close - timedelta(minutes=1)
    before = stored_market_data_readiness(final, now=close - timedelta(seconds=1), settings=settings)
    assert before["execution_fresh"] is False
    for offset in (0, 1, 70, 120):
        now = close + timedelta(seconds=offset)
        missing = stored_market_data_readiness(final - timedelta(minutes=1), now=now, settings=settings)
        assert missing["healthy"] is (offset < 120)
        assert missing["execution_fresh"] is False
        assert missing["reason"] == ("closing_bar_pending" if offset < 120 else "completed_session_stale")
        current = stored_market_data_readiness(final, now=now, settings=settings)
        assert current["healthy"] is True
        assert current["execution_fresh"] is False
        assert current["market_live"] is False


def test_completed_session_rejects_future_and_after_close_candles():
    settings = CandleValidationSettings(holidays=set())
    close = datetime(2026, 12, 9, 15, 30, tzinfo=IST)
    for latest in (close, close + timedelta(minutes=1), close + timedelta(hours=1)):
        result = stored_market_data_readiness(latest, now=close + timedelta(minutes=2), settings=settings)
        assert result["healthy"] is False
        assert result["execution_fresh"] is False


def test_open_boundary_does_not_accept_previous_session_for_execution():
    settings = CandleValidationSettings(holidays=set())
    opening = datetime(2026, 12, 9, 9, 15, tzinfo=IST)
    latest = datetime(2026, 12, 8, 15, 29, tzinfo=IST)
    for now in (opening - timedelta(seconds=1), opening):
        assert stored_market_data_readiness(latest, now=now, settings=settings)["execution_fresh"] is False


def test_opening_bar_pending_is_bounded_and_never_execution_fresh():
    settings = CandleValidationSettings(holidays=set(), delayed_feed_tolerance_seconds=60)
    opening = datetime(2026, 12, 14, 9, 15, tzinfo=IST)
    previous = datetime(2026, 12, 11, 15, 29, tzinfo=IST)
    for seconds in (0, 59, 119):
        result = stored_market_data_readiness(previous, now=opening + timedelta(seconds=seconds), settings=settings)
        assert result["healthy"] is True
        assert result["execution_fresh"] is False
        assert result["reason"] == "opening_bar_pending"
    result = stored_market_data_readiness(previous, now=opening + timedelta(seconds=120), settings=settings)
    assert result["healthy"] is False
    assert result["execution_fresh"] is False


def test_opening_window_does_not_mask_missing_old_or_future_data():
    settings = CandleValidationSettings(holidays=set())
    opening = datetime(2026, 12, 14, 9, 15, tzinfo=IST)
    for latest in (None, datetime(2026, 12, 10, 15, 29, tzinfo=IST), opening + timedelta(seconds=1)):
        result = stored_market_data_readiness(latest, now=opening, settings=settings)
        assert result["healthy"] is False
        assert result["execution_fresh"] is False
    result = stored_market_data_readiness(opening, now=opening + timedelta(minutes=1), settings=settings)
    assert result["healthy"] is True
    assert result["execution_fresh"] is True


def test_dec14_boundary_replay_rejects_unfinished_and_old_candles():
    settings = CandleValidationSettings(holidays=set(), delayed_feed_tolerance_seconds=60)
    opening = datetime(2026, 12, 14, 9, 15, tzinfo=IST)
    previous = datetime(2026, 12, 11, 15, 29, tzinfo=IST)
    for seconds in (25, 90):
        result = stored_market_data_readiness(previous, now=opening + timedelta(seconds=seconds), settings=settings)
        assert result["healthy"] and not result["execution_fresh"]
    assert not stored_market_data_readiness(opening, now=opening + timedelta(seconds=25), settings=settings)["execution_fresh"]
    close = datetime(2026, 12, 14, 15, 30, tzinfo=IST)
    for latest in (None, previous, close - timedelta(minutes=3), close + timedelta(seconds=1)):
        result = stored_market_data_readiness(latest, now=close, settings=settings)
        assert not result["healthy"] and not result["execution_fresh"]
    result = stored_market_data_readiness(close - timedelta(minutes=1), now=close + timedelta(seconds=53), settings=settings)
    assert result["healthy"] and not result["execution_fresh"]


def test_shared_ingestion_outage_overrides_opening_grace_and_recovers(monkeypatch):
    from Backend.application.market_data_readiness import (
        apply_ingestion_outcome, publish_ingestion_outcome,
    )
    from Backend.application.redis_service import redis_service

    shared = {}
    def write(key, payload, *, ttl_seconds):
        shared[key] = payload
        return True
    monkeypatch.setattr(redis_service, "set_json", write)
    monkeypatch.setattr(redis_service, "get_json", shared.get)
    opening = {"healthy": True, "execution_fresh": False, "reason": "opening_bar_pending"}
    assert publish_ingestion_outcome("NIFTY", "1m", False)
    assert apply_ingestion_outcome(opening, "NIFTY", "1m") == {
        "healthy": False, "execution_fresh": False, "reason": "provider_ingestion_failed"}
    assert apply_ingestion_outcome(opening, "BANKNIFTY", "1m")["reason"] == "provider_ingestion_unverified"
    assert publish_ingestion_outcome("NIFTY", "1m", True)
    assert apply_ingestion_outcome(opening, "NIFTY", "1m") == opening


def test_missing_ingestion_state_blocks_live_readiness(monkeypatch):
    from Backend.application.market_data_readiness import apply_ingestion_outcome
    from Backend.application.redis_service import redis_service
    live = {"healthy": True, "execution_fresh": True, "market_live": True}
    for outcome in (None, {}, {"healthy": "true"}, {"healthy": 1}):
        monkeypatch.setattr(redis_service, "get_json", lambda key: outcome)
        result = apply_ingestion_outcome(live, "NIFTY", "1m")
        assert result["healthy"] is False
        assert result["execution_fresh"] is False
        assert result["reason"] == "provider_ingestion_unverified"


def test_ingestion_success_lease_is_bounded(monkeypatch):
    from Backend.application.market_data_readiness import publish_ingestion_outcome
    from Backend.application.redis_service import redis_service
    writes = []
    def write(key, payload, *, ttl_seconds):
        writes.append((payload, ttl_seconds))
        return True
    monkeypatch.setattr(redis_service, "set_json", write)
    assert publish_ingestion_outcome("NIFTY", "1m", True)
    assert publish_ingestion_outcome("NIFTY", "1m", False)
    assert writes == [({"healthy": True}, 120), ({"healthy": False}, 86400)]


def test_legacy_ingestion_success_cannot_authorize_execution(monkeypatch):
    from Backend.application.market_data_readiness import apply_ingestion_outcome
    from Backend.application.redis_service import redis_service
    legacy = {"quantgrid:ingestion:outcome:NIFTY:1m": {"healthy": True}}
    monkeypatch.setattr(redis_service, "get_json", legacy.get)
    result = apply_ingestion_outcome({"healthy": True, "execution_fresh": True, "market_live": True}, "NIFTY", "1m")
    assert result["execution_fresh"] is False
    assert result["reason"] == "provider_ingestion_unverified"

def test_closing_bar_pending_requires_verified_ingestion_lease(monkeypatch):
    from Backend.application.market_data_readiness import apply_ingestion_outcome
    from Backend.application.redis_service import redis_service

    close = datetime(2026, 12, 17, 15, 30, tzinfo=IST)
    settings = CandleValidationSettings(holidays=set(), delayed_feed_tolerance_seconds=60)
    for seconds in (20, 89, 119):
        pending = stored_market_data_readiness(close - timedelta(minutes=2),
                                               now=close + timedelta(seconds=seconds), settings=settings)
        assert pending["reason"] == "closing_bar_pending"
        for outcome, reason in (
            (None, "provider_ingestion_unverified"),
            ({}, "provider_ingestion_unverified"),
            ({"healthy": 1}, "provider_ingestion_unverified"),
            ({"healthy": False}, "provider_ingestion_failed"),
            ({"healthy": True}, "closing_bar_pending"),
        ):
            monkeypatch.setattr(redis_service, "get_json", lambda key: outcome)
            result = apply_ingestion_outcome(pending, "NIFTY", "1m")
            assert result["healthy"] is (reason == "closing_bar_pending")
            assert result["reason"] == reason
            assert result["execution_fresh"] is False

    monkeypatch.setattr(redis_service, "get_json", lambda key: None)
    completed = stored_market_data_readiness(close - timedelta(minutes=1),
                                             now=close + timedelta(minutes=3), settings=settings)
    assert apply_ingestion_outcome(completed, "NIFTY", "1m") == completed
    stale = stored_market_data_readiness(close - timedelta(minutes=2),
                                         now=close + timedelta(seconds=120), settings=settings)
    monkeypatch.setattr(redis_service, "get_json", lambda key: {"healthy": True})
    assert not apply_ingestion_outcome(stale, "NIFTY", "1m")["healthy"]


def test_production_ingestion_readiness_requires_independent_fence(tmp_path, monkeypatch):
    from Backend.application.market_data_readiness import (
        publish_ingestion_outcome, apply_ingestion_outcome,
    )
    from Backend.application.redis_service import redis_service

    monkeypatch.setenv("QUANTGRID_ENV", "production")
    monkeypatch.setenv("QUANTGRID_INGESTION_FENCE_DIR", str(tmp_path))
    records = {}
    fail = [False]

    def write(key, record, *, ttl_seconds):
        if fail[0]:
            return False
        records[key] = dict(record)
        return True

    monkeypatch.setattr(redis_service, "get_json", records.get)
    monkeypatch.setattr(redis_service, "set_json", write)
    live = {"healthy": True, "execution_fresh": True, "market_live": True}
    old = "a" * 32
    new = "b" * 32
    assert publish_ingestion_outcome("NIFTY", "1m", False, old)
    assert publish_ingestion_outcome("NIFTY", "1m", True, old)
    assert apply_ingestion_outcome(live, "NIFTY", "1m")["execution_fresh"]
    fail[0] = True
    assert not publish_ingestion_outcome("NIFTY", "1m", False, new)
    assert records["quantgrid:ingestion:outcome:v3:NIFTY:1m"]["healthy"]
    result = apply_ingestion_outcome(live, "NIFTY", "1m")
    assert result["execution_fresh"] is False
    assert result["healthy"] is False
    assert result["reason"] == "provider_ingestion_failed"
    fail[0] = False
    assert publish_ingestion_outcome("NIFTY", "1m", False, new)
    assert publish_ingestion_outcome("NIFTY", "1m", True, new)
    assert apply_ingestion_outcome(live, "NIFTY", "1m")["execution_fresh"]
