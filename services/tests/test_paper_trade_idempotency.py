from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import inspect, text


ROOT = Path(__file__).resolve().parents[2]
SERVICE_ROOT = ROOT / "services" / "trading-service"
sys.path.insert(0, str(SERVICE_ROOT))


def _reset_backend_modules() -> None:
    for name in list(sys.modules):
        if name == "Backend" or name.startswith("Backend."):
            del sys.modules[name]


def _configure_sqlalchemy_store(monkeypatch) -> None:
    monkeypatch.setenv("QUANTGRID_ENV", "ci")
    monkeypatch.setenv(
        "QUANTGRID_AUTH_SECRET",
        "test-secret-value-that-is-long-enough-12345",
    )
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    _reset_backend_modules()

    from Backend.core.database import init_database

    init_database()


def test_same_strategy_symbol_and_signal_time_is_idempotent(monkeypatch):
    _configure_sqlalchemy_store(monkeypatch)

    from Backend.application import paper_trade_store
    from Backend.core.database import engine

    payload = {
        "strategy": "breakout",
        "symbol": "NIFTY",
        "side": "BUY",
        "entry": 22800,
        "stop_loss": 22750,
        "target": 22900,
        "status": "paper_simulated",
        "signal_time": "2026-09-28T10:00:00+00:00",
    }

    first = paper_trade_store.create_paper_trade(payload)
    second = paper_trade_store.create_paper_trade(payload)

    assert second["id"] == first["id"]
    assert first["replayed"] is False
    assert second["replayed"] is True

    with engine.connect() as connection:
        trade_count = connection.execute(
            text(
                """
                SELECT COUNT(*)
                FROM paper_trades
                WHERE strategy = 'breakout'
                  AND symbol = 'NIFTY'
                  AND signal_time = '2026-09-28 10:00:00.000000'
                """
            )
        ).scalar_one()
        journal_count = connection.execute(
            text(
                """
                SELECT COUNT(*)
                FROM trade_journal
                WHERE strategy = 'breakout'
                  AND symbol = 'NIFTY'
                  AND source = 'paper_trade'
                """
            )
        ).scalar_one()

    assert trade_count == 1
    assert journal_count == 1


def test_signal_identity_unique_index_is_installed(monkeypatch):
    _configure_sqlalchemy_store(monkeypatch)

    from Backend.core.database import engine

    indexes = inspect(engine).get_indexes("paper_trades")
    identity = next(
        index
        for index in indexes
        if index["name"] == "uq_paper_trades_signal_identity"
    )

    assert bool(identity["unique"]) is True
    assert identity["column_names"] == ["strategy", "symbol", "signal_time"]


def test_different_signal_times_create_distinct_paper_trades(monkeypatch):
    _configure_sqlalchemy_store(monkeypatch)

    from Backend.application import paper_trade_store

    base = {
        "strategy": "breakout",
        "symbol": "NIFTY",
        "side": "BUY",
        "entry": 22800,
        "stop_loss": 22750,
        "target": 22900,
        "status": "paper_simulated",
    }

    first = paper_trade_store.create_paper_trade(
        {**base, "signal_time": "2026-09-28T10:00:00+00:00"}
    )
    second = paper_trade_store.create_paper_trade(
        {**base, "signal_time": "2026-09-28T10:01:00+00:00"}
    )

    assert second["id"] != first["id"]


def test_real_postgres_concurrent_paper_trade_replay(monkeypatch):
    import os
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from uuid import uuid4

    import pytest
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from Backend.core import database
    from Backend.application import paper_trade_store
    from Backend.domain.trading_store_models import PaperTradeRecord, TradeJournalRecord

    url = os.getenv("QUANTGRID_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("isolated PostgreSQL test database required")
    engine = create_engine(url)
    assert engine.dialect.name == "postgresql"
    strategy = "replay-" + uuid4().hex
    try:
        PaperTradeRecord.__table__.create(engine, checkfirst=True)
        TradeJournalRecord.__table__.create(engine, checkfirst=True)
        monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine))
        payload = {"strategy": strategy, "symbol": "BANKNIFTY", "side": "BUY",
                   "entry": 100, "stop_loss": 95, "target": 110,
                   "signal_time": "2026-09-28T10:00:00+00:00"}
        # Exercise the real SQLAlchemy persistence path without initializing unrelated stores.
        monkeypatch.setattr(paper_trade_store, "init_paper_trade_store", lambda: None)
        monkeypatch.setattr(paper_trade_store, "_use_sqlite", lambda: False)
        barrier = Barrier(8)

        def attempt(_):
            barrier.wait(timeout=15)
            return paper_trade_store.create_paper_trade(payload)

        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(attempt, range(8)))
        assert len({row["id"] for row in rows}) == 1
        assert sum(not row["replayed"] for row in rows) == 1
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM paper_trades WHERE strategy=:s"), {"s": strategy}).scalar_one() == 1
            assert conn.execute(text("SELECT count(*) FROM trade_journal WHERE strategy=:s"), {"s": strategy}).scalar_one() == 1
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM trade_journal WHERE strategy=:s"), {"s": strategy})
            conn.execute(text("DELETE FROM paper_trades WHERE strategy=:s"), {"s": strategy})
        engine.dispose()
