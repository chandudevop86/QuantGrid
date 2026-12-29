from types import SimpleNamespace

from Backend.application import recommendation_store as store


def clear_cache():
    store._invalidate_recommendation_metrics_cache()


def test_metrics_cache_returns_cached_snapshot(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_FILE", tmp_path / "recommendations.sqlite3")
    clear_cache()

    calls = []
    monkeypatch.setattr(
        store,
        "_calculate_recommendation_metrics",
        lambda limit: calls.append(limit) or {"total_recommendations": 12},
    )

    first = store.recommendation_metrics()
    second = store.recommendation_metrics()

    assert first == second
    assert calls == [500]


def test_metrics_cache_returns_independent_copies(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_FILE", tmp_path / "recommendations.sqlite3")
    clear_cache()

    monkeypatch.setattr(
        store,
        "_calculate_recommendation_metrics",
        lambda limit: {"nested": {"count": 5}},
    )

    first = store.recommendation_metrics()
    first["nested"]["count"] = 999

    second = store.recommendation_metrics()
    assert second["nested"]["count"] == 5


def test_metrics_cache_expires(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_FILE", tmp_path / "recommendations.sqlite3")
    clear_cache()

    clock = [100.0]
    calls = []

    monkeypatch.setattr(store.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        store,
        "_calculate_recommendation_metrics",
        lambda limit: calls.append(limit) or {"total_recommendations": len(calls)},
    )

    assert store.recommendation_metrics()["total_recommendations"] == 1
    clock[0] += store._METRICS_CACHE_TTL_SECONDS - 1
    assert store.recommendation_metrics()["total_recommendations"] == 1

    clock[0] += 2
    assert store.recommendation_metrics()["total_recommendations"] == 2
    assert calls == [500, 500]


def test_outcome_update_invalidates_metrics_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_FILE", tmp_path / "recommendations.sqlite3")
    clear_cache()

    decision = SimpleNamespace(
        trade_recommendation="Buy CE",
        confidence=80,
        market_bias="Bullish",
        risk_level="Low",
        data_status="Valid",
        invalidation_level="25000",
        to_dict=lambda: {},
    )

    recorded = store.record_recommendation(
        "NIFTY",
        decision,
        decision_id="CACHE-TEST-001",
    )
    assert recorded["decision_id"] == "CACHE-TEST-001"

    before = store.recommendation_metrics()
    assert before["executed_trades"] == 0

    updated = store.record_recommendation_outcome(
        "CACHE-TEST-001",
        outcome="WIN",
        pnl=100.0,
        actual_direction="BULLISH",
    )
    assert updated["outcome"] == "WIN"

    after = store.recommendation_metrics()
    assert after["executed_trades"] == 1
    assert after["won_trades"] == 1
    assert after["win_rate"] == 1.0

    clear_cache()


def test_cached_metrics_match_reference_calculation(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_FILE", tmp_path / "equivalence.sqlite3")
    clear_cache()
    store.init_recommendation_store()

    payloads = [
        {
            "factors": {
                "final_decision": {
                    "trade_quality": "Good",
                    "risk_reward_ratio": 2.0,
                    "selected_strategy": "Momentum",
                },
                "checklist": {
                    "price_action": {"pattern": "Breakout"},
                    "market_regime": {"regime": "Trending"},
                },
            }
        },
        {
            "factors": {
                "final_decision": {
                    "trade_quality": "Average",
                    "risk_reward_ratio": 1.0,
                    "block_reasons": ["Low confidence"],
                },
            }
        },
        {},
    ]

    rows = [
        ("EQ-001", "Buy CE", 80, "WIN", 150.0, None, payloads[0]),
        ("EQ-002", "Buy PE", 65, "LOSS", -75.0, None, payloads[1]),
        ("EQ-003", "No Trade", 40, None, 0.0, None, payloads[2]),
    ]

    with store._connect() as connection:
        for decision_id, recommendation, confidence, outcome, pnl, direction, payload in rows:
            connection.execute(
                """
                INSERT INTO recommendations (
                    decision_id, symbol, recommendation, confidence,
                    market_bias, payload_json, outcome, pnl,
                    actual_direction, created_at, updated_at
                ) VALUES (?, 'NIFTY', ?, ?, 'Neutral', ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision_id,
                    recommendation,
                    confidence,
                    __import__("json").dumps(payload),
                    outcome,
                    pnl,
                    direction,
                    store.utc_now(),
                    store.utc_now(),
                ),
            )

    reference = store._calculate_recommendation_metrics(500)
    cached = store.recommendation_metrics(500)

    assert cached == reference
    clear_cache()


def test_metrics_cache_does_not_cache_database_errors(monkeypatch, tmp_path):
    import sqlite3

    monkeypatch.setattr(store, "DB_FILE", tmp_path / "failed-read.sqlite3")
    clear_cache()

    calls = []

    def fail_then_succeed(limit):
        calls.append(limit)
        if len(calls) == 1:
            raise sqlite3.OperationalError("temporary database failure")
        return {"total_recommendations": 7}

    monkeypatch.setattr(store, "_calculate_recommendation_metrics", fail_then_succeed)

    try:
        store.recommendation_metrics()
        assert False, "Expected the database error to propagate"
    except sqlite3.OperationalError:
        pass

    result = store.recommendation_metrics()
    assert result["total_recommendations"] == 7
    assert calls == [500, 500]


def test_metrics_cache_uses_canonical_database_path(monkeypatch, tmp_path):
    database = tmp_path / "recommendations.sqlite3"
    database.touch()
    clear_cache()

    calls = []
    monkeypatch.setattr(
        store,
        "_calculate_recommendation_metrics",
        lambda limit: calls.append(limit) or {"total_recommendations": 3},
    )

    monkeypatch.setattr(store, "DB_FILE", database)
    first = store.recommendation_metrics()

    monkeypatch.setattr(store, "DB_FILE", database.parent / "." / database.name)
    second = store.recommendation_metrics()

    assert first == second
    assert calls == [500]


def test_metrics_cache_is_bounded(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_FILE", tmp_path / "bounded.sqlite3")
    clear_cache()

    monkeypatch.setattr(
        store,
        "_calculate_recommendation_metrics",
        lambda limit: {"total_recommendations": limit},
    )

    for limit in range(store._METRICS_CACHE_MAX_ENTRIES + 10):
        store.recommendation_metrics(limit)

    assert len(store._METRICS_CACHE) <= store._METRICS_CACHE_MAX_ENTRIES


def test_metrics_cache_invalidation_during_calculation_prevents_stale_store(
    monkeypatch, tmp_path
):
    import threading

    monkeypatch.setattr(store, "DB_FILE", tmp_path / "invalidation-race.sqlite3")
    clear_cache()

    started = threading.Event()
    release = threading.Event()
    results = []

    def delayed_calculation(limit):
        started.set()
        assert release.wait(timeout=5)
        return {"total_recommendations": 1}

    monkeypatch.setattr(store, "_calculate_recommendation_metrics", delayed_calculation)

    worker = threading.Thread(target=lambda: results.append(store.recommendation_metrics()))
    worker.start()

    assert started.wait(timeout=5)
    store._invalidate_recommendation_metrics_cache()
    release.set()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert results == [{"total_recommendations": 1}]
    assert store._METRICS_CACHE == {}
