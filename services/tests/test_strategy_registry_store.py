from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from Backend.application import strategy_registry_store
from Backend.core.database import Base
from Backend.domain.governance_models import Strategy, StrategyGovernanceAudit


@pytest.fixture
def registry_db(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[Strategy.__table__, StrategyGovernanceAudit.__table__])
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(strategy_registry_store, "_legacy_store_if_requested", lambda: None)
    monkeypatch.setattr(strategy_registry_store, "_session", lambda: session_factory())
    return session_factory


def test_sqlalchemy_registry_store_is_authoritative_for_runtime_metadata(registry_db):
    saved = strategy_registry_store.upsert_strategy_governance(
        {
            "name": "AMD",
            "version": "1.4.2",
            "enabled": True,
            "rollout_pct": 75,
            "supported_regimes": ["Trending"],
            "owner": "research",
        }
    )

    assert saved["name"] == "amd"
    assert saved["version"] == "1.4.2"
    assert strategy_registry_store.get_strategy_governance("AMD")["rollout_pct"] == 75

    audit = strategy_registry_store.record_strategy_governance_audit("registered", "amd", {"source": "test"})
    assert audit["strategy"] == "amd"
    assert strategy_registry_store.list_strategy_governance_audit()[0]["details"] == {"source": "test"}


def test_registration_audit_is_idempotent_and_configuration_events_preserved(registry_db):
    strategy_registry_store.upsert_strategy_governance({"name": "amd"})
    first = strategy_registry_store.record_strategy_governance_audit(
        "registered", "amd", {"source": "initial"}
    )
    for _ in range(10):
        strategy_registry_store.upsert_strategy_governance({"name": "amd"}, overwrite=False)
        assert strategy_registry_store.record_strategy_governance_audit(
            "registered", "AMD", {"source": "repeat"}
        ) == first
    for _ in range(2):
        strategy_registry_store.record_strategy_governance_audit(
            "configured", "amd", {"enabled": False}
        )
    rows = strategy_registry_store.list_strategy_governance_audit()
    assert len(rows) == 3
    assert sum(row["event"] == "registered" for row in rows) == 1
    assert sum(row["event"] == "configured" for row in rows) == 2


def test_postgres_concurrent_registration_audit(monkeypatch):
    import os
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from uuid import uuid4

    url = os.environ.get("QUANTGRID_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Isolated PostgreSQL test URL required")
    engine = create_engine(url)
    schema = "governance_test_" + uuid4().hex
    from sqlalchemy.schema import CreateSchema, DropSchema

    with engine.begin() as conn:
        conn.execute(CreateSchema(schema))
    scoped = engine.execution_options(schema_translate_map={None: schema})
    try:
        Base.metadata.create_all(scoped, tables=[Strategy.__table__, StrategyGovernanceAudit.__table__])
        factory = sessionmaker(bind=scoped)
        monkeypatch.setattr(strategy_registry_store, "_legacy_store_if_requested", lambda: None)
        monkeypatch.setattr(strategy_registry_store, "_session", factory)
        strategy_registry_store.upsert_strategy_governance({"name": "amd"})
        barrier = Barrier(4)

        def register():
            barrier.wait(timeout=10)
            return strategy_registry_store.record_strategy_governance_audit(
                "registered", "amd", {"source": "concurrent"}
            )["id"]

        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(lambda _: register(), range(4)))
        assert len(set(ids)) == 1
        assert len(strategy_registry_store.list_strategy_governance_audit()) == 1
    finally:
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        engine.dispose()
