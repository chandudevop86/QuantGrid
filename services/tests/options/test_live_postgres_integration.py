"""Opt-in real PostgreSQL concurrency tests.

Run with QUANTGRID_TEST_POSTGRES_URL pointing at an isolated disposable test DB.
Never point this suite at production: the account rows are test-owned.
"""
import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from Backend.application.options.live_postgres_reservation import (
    PostgresReservationRejected, reserve_postgres_premium, bind_postgres_broker_order,
    transition_postgres_reservation, release_postgres_rejected_order,
)


@pytest.fixture
def pg():
    url = os.environ.get("QUANTGRID_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("set QUANTGRID_TEST_POSTGRES_URL to an isolated PostgreSQL test database")
    engine = create_engine(url, pool_size=5, max_overflow=5)
    if engine.dialect.name != "postgresql":
        engine.dispose()
        pytest.fail("QUANTGRID_TEST_POSTGRES_URL must be PostgreSQL")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS option_live_account_locks (
                broker_account_id TEXT PRIMARY KEY
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS option_live_pg_reservations (
                id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                broker_account_id TEXT NOT NULL REFERENCES option_live_account_locks(broker_account_id),
                actor_id TEXT NOT NULL,
                idem_key TEXT NOT NULL,
                premium_rupees NUMERIC(14,2) NOT NULL CHECK(premium_rupees > 0),
                state TEXT NOT NULL CHECK(state IN ('reserved','submitted','unknown','filled','released')),
                UNIQUE(broker_account_id, actor_id, idem_key)
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS option_live_pg_order_bindings (
                reservation_id BIGINT PRIMARY KEY REFERENCES option_live_pg_reservations(id),
                broker_account_id TEXT NOT NULL REFERENCES option_live_account_locks(broker_account_id),
                broker_order_id TEXT NOT NULL,
                security_id TEXT NOT NULL,
                UNIQUE (broker_account_id, broker_order_id)
            )
        """))
    with engine.begin() as conn:
        conn.execute(text("""CREATE TABLE IF NOT EXISTS option_live_submission_intents (
    reservation_id BIGINT PRIMARY KEY REFERENCES option_live_pg_reservations(id),
    submission_id UUID NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
)"""))
    with engine.begin() as conn:
        conn.execute(text("""CREATE TABLE IF NOT EXISTS option_live_order_fingerprints (
            reservation_id BIGINT PRIMARY KEY REFERENCES option_live_submission_intents(reservation_id),
            correlation_id VARCHAR(30) NOT NULL UNIQUE,
            security_id TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK(quantity > 0),
            limit_price NUMERIC(14,2) NOT NULL CHECK(limit_price > 0)
        )"""))
    account = "integration-" + uuid4().hex
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO option_live_account_locks VALUES (:account)"), {"account": account})
    yield engine, account
    with engine.begin() as conn:
        conn.execute(text("""DELETE FROM option_live_order_fingerprints WHERE reservation_id IN
            (SELECT id FROM option_live_pg_reservations WHERE broker_account_id=:account)"""), {"account": account})
        conn.execute(text("""DELETE FROM option_live_submission_intents WHERE reservation_id IN
            (SELECT id FROM option_live_pg_reservations WHERE broker_account_id=:account)"""), {"account": account})
        conn.execute(text("DELETE FROM option_live_pg_order_bindings WHERE broker_account_id=:account"),
                     {"account": account})
        conn.execute(text("DELETE FROM option_live_pg_reservations WHERE broker_account_id=:account"),
                     {"account": account})
        conn.execute(text("DELETE FROM option_live_account_locks WHERE broker_account_id=:account"),
                     {"account": account})
    engine.dispose()


def test_concurrent_reservations_never_exceed_cap(pg):
    engine, account = pg

    def reserve(i):
        try:
            return reserve_postgres_premium(
                engine, broker_account_id=account, actor_id="trader",
                key=f"parallel-request-{i:08d}", premium_rupees=1000)
        except PostgresReservationRejected:
            return None

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(reserve, range(10)))
    assert sum(result is not None for result in results) == 5
    with engine.connect() as conn:
        total = conn.execute(text("""
            SELECT COALESCE(SUM(premium_rupees),0) FROM option_live_pg_reservations
            WHERE broker_account_id=:account AND state <> 'released'
        """), {"account": account}).scalar_one()
    assert Decimal(str(total)) == Decimal("5000")


def test_idempotent_replay_and_amount_conflict(pg):
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="same-request-identifier-0001")
    first = reserve_postgres_premium(engine, **args, premium_rupees=1250)
    again = reserve_postgres_premium(engine, **args, premium_rupees=1250)
    assert first["reservation_id"] == again["reservation_id"]
    assert again["replayed"] is True
    with pytest.raises(PostgresReservationRejected, match="idempotency"):
        reserve_postgres_premium(engine, **args, premium_rupees=1251)


def test_account_isolation_and_unprovisioned_rejection(pg):
    engine, account = pg
    with pytest.raises(PostgresReservationRejected, match="not provisioned"):
        reserve_postgres_premium(
            engine, broker_account_id="unprovisioned-" + uuid4().hex,
            actor_id="trader", key="new-request-identifier-0001",
            premium_rupees=100)
    assert reserve_postgres_premium(
        engine, broker_account_id=account, actor_id="trader",
        key="new-request-identifier-0001", premium_rupees=100)["state"] == "reserved"


def test_immutable_order_binding_and_replay(pg):
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="binding-request-identifier-0001")
    reserve_postgres_premium(engine, **args, premium_rupees=250)
    first = bind_postgres_broker_order(
        engine, **args, broker_order_id="order-1", security_id="12345")
    replay = bind_postgres_broker_order(
        engine, **args, broker_order_id="order-1", security_id="12345")
    assert first["bound"] is True and first["replayed"] is False
    assert replay["replayed"] is True
    with pytest.raises(PostgresReservationRejected, match="immutable"):
        bind_postgres_broker_order(
            engine, **args, broker_order_id="order-2", security_id="12345")


def test_order_cannot_bind_to_second_reservation(pg):
    engine, account = pg
    first = dict(broker_account_id=account, actor_id="trader",
                 key="binding-request-identifier-0002")
    second = dict(broker_account_id=account, actor_id="trader",
                  key="binding-request-identifier-0003")
    for args in (first, second):
        reserve_postgres_premium(engine, **args, premium_rupees=250)
    bind_postgres_broker_order(
        engine, **first, broker_order_id="unique-order-1", security_id="12345")
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        bind_postgres_broker_order(
            engine, **second, broker_order_id="unique-order-1", security_id="12345")


def test_real_postgres_submission_state_machine(pg):
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="transition-request-identifier-0001")
    reserve_postgres_premium(engine, **args, premium_rupees=300)
    with pytest.raises(PostgresReservationRejected, match="binding required"):
        transition_postgres_reservation(
            engine, **args, expected_state="reserved", next_state="unknown")
    bind_postgres_broker_order(
        engine, **args, broker_order_id="transition-order-1", security_id="12345")
    unknown = transition_postgres_reservation(
        engine, **args, expected_state="reserved", next_state="unknown")
    assert unknown["state"] == "unknown"
    with pytest.raises(PostgresReservationRejected, match="state mismatch"):
        transition_postgres_reservation(
            engine, **args, expected_state="reserved", next_state="unknown")
    submitted = transition_postgres_reservation(
        engine, **args, expected_state="unknown", next_state="submitted")
    assert submitted["state"] == "submitted"
    with engine.connect() as conn:
        state = conn.execute(text("""
            SELECT state FROM option_live_pg_reservations
            WHERE broker_account_id=:account AND idem_key=:key
        """), {"account": account, "key": args["key"]}).scalar_one()
    assert state == "submitted"


def test_real_postgres_release_fails_closed_without_account_identity(pg):
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="identity-request-identifier-0001")
    reserve_postgres_premium(engine, **args, premium_rupees=300)
    bind_postgres_broker_order(
        engine, **args, broker_order_id="identity-order-1", security_id="12345")
    transition_postgres_reservation(
        engine, **args, expected_state="reserved", next_state="unknown")

    class FakeClient:
        def get_fund_limits(self):
            return {"status": "success", "data": {"dhanClientId": "wrong-account"}}

        def get_order_list(self):
            raise AssertionError("order list must not be read with mismatched identity")

    from Backend.application.options.dhan_account_identity import DhanIdentityUnavailable
    with pytest.raises(DhanIdentityUnavailable):
        release_postgres_rejected_order(
            engine, **args, broker_order_id="identity-order-1",
            security_id="12345", sdk_client=FakeClient(),
            configured_client_id=account)
    with engine.connect() as conn:
        state = conn.execute(text("""
            SELECT state FROM option_live_pg_reservations
            WHERE broker_account_id=:account AND idem_key=:key
        """), {"account": account, "key": args["key"]}).scalar_one()
    assert state == "unknown"


def test_timeout_restart_preserves_unknown_and_blocks_second_submission(pg):
    """A timeout leaves exposure held across a new DB connection/process boundary.

    This exercises durable state, not an actual Dhan SDK submission.
    """
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="restart-timeout-request-0001")
    first = reserve_postgres_premium(engine, **args, premium_rupees=4900)
    bind_postgres_broker_order(
        engine, **args, broker_order_id="timeout-order-1", security_id="12345")
    transition_postgres_reservation(
        engine, **args, expected_state="reserved", next_state="unknown")

    # New engine simulates a fresh worker after the previous process died.
    restarted = create_engine(os.environ["QUANTGRID_TEST_POSTGRES_URL"])
    try:
        replay = reserve_postgres_premium(
            restarted, **args, premium_rupees=4900)
        assert replay["replayed"] is True
        assert replay["reservation_id"] == first["reservation_id"]
        assert replay["state"] == "unknown"

        with pytest.raises(PostgresReservationRejected, match="state mismatch"):
            transition_postgres_reservation(
                restarted, **args, expected_state="reserved", next_state="unknown")
        with pytest.raises(PostgresReservationRejected, match="reserved state"):
            bind_postgres_broker_order(
                restarted, **args, broker_order_id="timeout-order-2",
                security_id="12345")
        with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
            reserve_postgres_premium(
                restarted, broker_account_id=account, actor_id="trader",
                key="second-after-timeout-request-0002", premium_rupees=200)
        with restarted.connect() as conn:
            state = conn.execute(text("""
                SELECT state FROM option_live_pg_reservations
                WHERE broker_account_id=:account AND idem_key=:key
            """), {"account": account, "key": args["key"]}).scalar_one()
        assert state == "unknown"
    finally:
        restarted.dispose()


def test_timeout_broker_missing_order_does_not_release_exposure(pg):
    """A successful identity probe is insufficient when the broker order is absent."""
    from Backend.application.options.dhan_reconciliation_reader import (
        BrokerReconciliationUnavailable,
    )

    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="missing-broker-order-request-0001")
    reserve_postgres_premium(engine, **args, premium_rupees=4900)
    bind_postgres_broker_order(
        engine, **args, broker_order_id="missing-order-1", security_id="12345")
    transition_postgres_reservation(
        engine, **args, expected_state="reserved", next_state="unknown")

    class MissingOrderClient:
        def get_fund_limits(self):
            return {"status": "success", "data": {"dhanClientId": account}}

        def get_order_list(self):
            return {"status": "success", "data": []}

        def get_positions(self):
            return {"status": "success", "data": []}

    with pytest.raises(BrokerReconciliationUnavailable, match="missing or ambiguous"):
        release_postgres_rejected_order(
            engine, **args, broker_order_id="missing-order-1",
            security_id="12345", sdk_client=MissingOrderClient(),
            configured_client_id=account)
    with engine.connect() as conn:
        state = conn.execute(text("""
            SELECT state FROM option_live_pg_reservations
            WHERE broker_account_id=:account AND idem_key=:key
        """), {"account": account, "key": args["key"]}).scalar_one()
    assert state == "unknown"
    with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
        reserve_postgres_premium(
            engine, broker_account_id=account, actor_id="trader",
            key="new-order-after-missing-0001", premium_rupees=200)


def test_unbound_reservation_survives_restart_and_retains_cap(pg):
    """Missing broker identity must not permit release or a second reservation."""
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="unbound-restart-request-0001")
    first = reserve_postgres_premium(engine, **args, premium_rupees=5000)
    restarted = create_engine(os.environ["QUANTGRID_TEST_POSTGRES_URL"])
    try:
        replay = reserve_postgres_premium(restarted, **args, premium_rupees=5000)
        assert replay["replayed"] is True
        assert replay["reservation_id"] == first["reservation_id"]
        with pytest.raises(PostgresReservationRejected, match="binding required"):
            transition_postgres_reservation(
                restarted, **args, expected_state="reserved", next_state="unknown")
        with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
            reserve_postgres_premium(
                restarted, broker_account_id=account, actor_id="other",
                key="unbound-second-request-0002", premium_rupees=1)
    finally:
        restarted.dispose()


def test_concurrent_same_key_reserves_once(pg):
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="concurrent-replay-request-0001")
    def reserve(_):
        return reserve_postgres_premium(engine, **args, premium_rupees=5000)
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(reserve, range(10)))
    assert len({result["reservation_id"] for result in results}) == 1
    assert sum(not result["replayed"] for result in results) == 1


def test_reconciliation_outage_retains_exposure_across_restart(pg):
    """Simulated read-only broker outage must never free reserved exposure."""
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="outage-restart-request-0001")
    reserve_postgres_premium(engine, **args, premium_rupees=5000)
    bind_postgres_broker_order(
        engine, **args, broker_order_id="fake-outage-order", security_id="12345")
    transition_postgres_reservation(
        engine, **args, expected_state="reserved", next_state="unknown")

    class OfflineBroker:
        def get_fund_limits(self):
            raise TimeoutError("simulated offline broker")

    from Backend.application.options.dhan_account_identity import DhanIdentityUnavailable
    with pytest.raises(DhanIdentityUnavailable):
        release_postgres_rejected_order(
            engine, **args, broker_order_id="fake-outage-order",
            security_id="12345", sdk_client=OfflineBroker(),
            configured_client_id=account)
    restarted = create_engine(os.environ["QUANTGRID_TEST_POSTGRES_URL"])
    try:
        replay = reserve_postgres_premium(restarted, **args, premium_rupees=5000)
        assert replay["state"] == "unknown"
        assert replay["replayed"] is True
        with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
            reserve_postgres_premium(
                restarted, broker_account_id=account, actor_id="other",
                key="outage-second-request-0002", premium_rupees=1)
    finally:
        restarted.dispose()


def test_submission_intent_single_concurrent_claim(pg):
    from Backend.application.options.live_submission_intent import claim_submission_intent
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader", key=uuid4().hex)
    reserve_postgres_premium(engine, **args, premium_rupees=5000)

    def attempt(_):
        try:
            return claim_submission_intent(engine, **args)
        except PostgresReservationRejected:
            return None

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, range(10)))
    assert sum(result is not None for result in results) == 1
    with engine.connect() as conn:
        assert conn.execute(text("""
            SELECT count(*) FROM option_live_submission_intents i
            JOIN option_live_pg_reservations r ON r.id=i.reservation_id
            WHERE r.broker_account_id=:account
        """), {"account": account}).scalar_one() == 1


@pytest.mark.parametrize("scenario", ["crash_before_call", "timeout_after_acceptance"])
def test_submission_intent_survives_simulated_restart(pg, scenario):
    from Backend.application.options.live_submission_intent import claim_submission_intent
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader", key=uuid4().hex)
    reserve_postgres_premium(engine, **args, premium_rupees=5000)
    claim = claim_submission_intent(engine, **args)
    simulated_calls = []
    if scenario == "timeout_after_acceptance":
        def fake_broker():
            simulated_calls.append(claim["submission_id"])
            raise TimeoutError("simulated accepted order with lost response")
        with pytest.raises(TimeoutError):
            fake_broker()
    restarted = create_engine(os.environ["QUANTGRID_TEST_POSTGRES_URL"])
    try:
        with pytest.raises(PostgresReservationRejected, match="claim unavailable"):
            claim_submission_intent(restarted, **args)
        replay = reserve_postgres_premium(restarted, **args, premium_rupees=5000)
        assert replay["state"] == "unknown"
        assert replay["replayed"] is True
        with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
            reserve_postgres_premium(restarted, broker_account_id=account,
                actor_id="other", key=uuid4().hex, premium_rupees=1)
        with restarted.connect() as conn:
            assert str(conn.execute(text("""
                SELECT submission_id FROM option_live_submission_intents WHERE reservation_id=:id
            """), {"id": claim["reservation_id"]}).scalar_one()) == claim["submission_id"]
        assert len(simulated_calls) == int(scenario == "timeout_after_acceptance")
    finally:
        restarted.dispose()


@pytest.mark.parametrize("scenario", ["partial_fill", "duplicate_order", "invalid_quantity"])
def test_simulated_ambiguous_or_partial_fill_retains_cap(pg, scenario):
    from Backend.application.options.dhan_reconciliation_reader import (
        BrokerReconciliationUnavailable,
    )

    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key=uuid4().hex)
    reserve_postgres_premium(engine, **args, premium_rupees=5000)
    bind_postgres_broker_order(
        engine, **args, broker_order_id="fake-order", security_id="12345")
    transition_postgres_reservation(
        engine, **args, expected_state="reserved", next_state="unknown")

    class FakeBroker:
        def get_fund_limits(self):
            return {"status": "success", "data": {"dhanClientId": account}}

        def get_order_list(self):
            order = {"orderId": "fake-order", "securityId": "12345",
                     "orderStatus": "CANCELLED", "filledQty": 1}
            if scenario == "invalid_quantity":
                order["filledQty"] = "0"
            rows = [order, dict(order)] if scenario == "duplicate_order" else [order]
            return {"status": "success", "data": rows}

        def get_positions(self):
            return {"status": "success", "data": []}

    error = (PostgresReservationRejected if scenario == "partial_fill"
             else BrokerReconciliationUnavailable)
    with pytest.raises(error):
        release_postgres_rejected_order(
            engine, **args, broker_order_id="fake-order", security_id="12345",
            sdk_client=FakeBroker(), configured_client_id=account)
    replay = reserve_postgres_premium(engine, **args, premium_rupees=5000)
    assert replay["state"] == "unknown"
    assert replay["replayed"] is True
    with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
        reserve_postgres_premium(
            engine, broker_account_id=account, actor_id="other",
            key=uuid4().hex, premium_rupees=1)


@pytest.mark.parametrize("accepted", [False, True])
def test_verified_recovery_restart_and_concurrency(pg, accepted, monkeypatch):
    from Backend.application.options.live_verified_recovery import claim_verified, reconcile_verified
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader", key=uuid4().hex)
    reserve_postgres_premium(engine, **args, premium_rupees=4998.5)
    contract = _mock_approved_contract(monkeypatch, 65)
    claim_args = dict(args, **contract, quantity=65, limit_price=76.9)
    def claim(_):
        try:
            return claim_verified(engine, **claim_args)
        except PostgresReservationRejected:
            return None
    with ThreadPoolExecutor(max_workers=10) as pool:
        claims = [x for x in pool.map(claim, range(10)) if x is not None]
    assert len(claims) == 1

    class SimulatedBroker:
        def __init__(self):
            self.orders = []
            self.calls = 0

        def simulate_acceptance(self):
            self.calls += 1
            self.orders.append(dict(dhanClientId=account, correlationId=claims[0],
                securityId="12345", quantity=65, price=76.9, transactionType="BUY",
                exchangeSegment="NSE_FNO", productType="INTRADAY", orderType="LIMIT",
                orderId="simulated-order", orderStatus="PENDING"))
            raise TimeoutError("response lost")

        def get_fund_limits(self):
            return {"status":"success","data":{"dhanClientId":account}}

        def get_order_list(self):
            return {"status":"success","data":list(self.orders)}

    broker = SimulatedBroker()
    if accepted:
        with pytest.raises(TimeoutError):
            broker.simulate_acceptance()
    restarted = create_engine(os.environ["QUANTGRID_TEST_POSTGRES_URL"])
    try:
        with pytest.raises(PostgresReservationRejected):
            claim_verified(restarted, **claim_args)
        recovery_args = dict(args, sdk_client=broker, configured_client_id=account)
        if accepted:
            original = broker.orders[0]
            for rows in ([dict(original, quantity=130)], [original, original], []):
                broker.orders = rows
                with pytest.raises(PostgresReservationRejected):
                    reconcile_verified(restarted, **recovery_args)
            broker.orders = [original]
            with ThreadPoolExecutor(max_workers=5) as pool:
                results = list(pool.map(lambda _: reconcile_verified(restarted, **recovery_args), range(5)))
            assert sum(not result["replayed"] for result in results) == 1
        else:
            with pytest.raises(PostgresReservationRejected):
                reconcile_verified(restarted, **recovery_args)
        assert reserve_postgres_premium(restarted, **args, premium_rupees=4998.5)["state"] == ("submitted" if accepted else "unknown")
        with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
            reserve_postgres_premium(restarted, broker_account_id=account, actor_id="other", key=uuid4().hex, premium_rupees=2)
        assert broker.calls == int(accepted)
    finally:
        restarted.dispose()


def test_verified_claim_survives_actual_process_exit(pg, monkeypatch):
    """Kill the submitting process after durable claim; no broker calls."""
    import subprocess
    import sys
    from Backend.application.options.live_verified_recovery import claim_verified
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader", key=uuid4().hex)
    reserve_postgres_premium(engine, **args, premium_rupees=5000)
    contract = _mock_approved_contract(monkeypatch, 100)
    child = """
import os, sys, json, hashlib
from datetime import datetime, timedelta, timezone
from Backend.application.options import trusted_master_store
from sqlalchemy import create_engine
from Backend.application.options.live_verified_recovery import claim_verified
engine = create_engine(os.environ["QUANTGRID_TEST_POSTGRES_URL"])
args = json.loads(sys.argv[1])
row = dict(security_id=args["security_id"], expiry=args["expiry"], strike=args["strike"], side=args["side"], lot_size=args["lot_size"], underlying="NIFTY", segment="NSE_FNO")
rows = [row]
digest = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()).hexdigest()
trusted_master_store.load_trusted_master = lambda: (rows, digest, datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat())
claim_verified(engine, **args, quantity=100, limit_price=50)
os._exit(73)
"""
    import json
    result = subprocess.run([sys.executable, "-c", child, json.dumps(dict(args, **contract))],
                            timeout=30, capture_output=True)
    assert result.returncode == 73, result.stderr.decode(errors="replace")
    assert reserve_postgres_premium(engine, **args, premium_rupees=5000)["state"] == "unknown"
    with pytest.raises(PostgresReservationRejected, match="claim unavailable"):
        claim_verified(engine, **args, **contract, quantity=100, limit_price=50)
    with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
        reserve_postgres_premium(engine, broker_account_id=account,
            actor_id="other", key=uuid4().hex, premium_rupees=1)
    with engine.connect() as conn:
        assert conn.execute(text("""
            SELECT count(*) FROM option_live_order_fingerprints f
            JOIN option_live_pg_reservations r ON r.id=f.reservation_id
            WHERE r.broker_account_id=:account
        """), {"account": account}).scalar_one() == 1


def _mock_approved_contract(monkeypatch, lot_size):
    import hashlib
    import json
    from datetime import datetime, timedelta, timezone
    from Backend.application.options import trusted_master_store
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    contract = dict(security_id="12345", expiry=(today + timedelta(days=7)).isoformat(),
                    strike=23000, side="CE", lot_size=lot_size)
    rows = [dict(contract, underlying="NIFTY", segment="NSE_FNO")]
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":"),
                                      ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    monkeypatch.setattr(trusted_master_store, "load_trusted_master",
                        lambda: (rows, digest, today.isoformat()))
    return contract
