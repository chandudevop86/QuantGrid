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
        results = list(pool.map(reserve, range(20)))
    assert sum(result is not None for result in results) == 15
    with engine.connect() as conn:
        total = conn.execute(text("""
            SELECT COALESCE(SUM(premium_rupees),0) FROM option_live_pg_reservations
            WHERE broker_account_id=:account AND state <> 'released'
        """), {"account": account}).scalar_one()
    assert Decimal(str(total)) == Decimal("15000")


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





def test_real_postgres_release_fails_closed_without_account_identity(pg, monkeypatch):
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="identity-request-identifier-0001")
    reserve_postgres_premium(engine, **args, premium_rupees=300)
    correlation = _verified_test_claim(engine, args, monkeypatch)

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


def test_timeout_restart_preserves_unknown_and_blocks_second_submission(pg, monkeypatch):
    """A timeout leaves exposure held across a new DB connection/process boundary.

    This exercises durable state, not an actual Dhan SDK submission.
    """
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="restart-timeout-request-0001")
    first = reserve_postgres_premium(engine, **args, premium_rupees=14900)
    correlation = _verified_test_claim(engine, args, monkeypatch)

    # New engine simulates a fresh worker after the previous process died.
    restarted = create_engine(os.environ["QUANTGRID_TEST_POSTGRES_URL"])
    try:
        replay = reserve_postgres_premium(
            restarted, **args, premium_rupees=14900)
        assert replay["replayed"] is True
        assert replay["reservation_id"] == first["reservation_id"]
        assert replay["state"] == "unknown"

        with pytest.raises(PostgresReservationRejected, match="legacy reservation transition disabled"):
            transition_postgres_reservation(
                restarted, **args, expected_state="reserved", next_state="unknown")
        with pytest.raises(PostgresReservationRejected, match="legacy broker binding disabled"):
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


def test_timeout_broker_missing_order_does_not_release_exposure(pg, monkeypatch):
    """A successful identity probe is insufficient when the broker order is absent."""
    from Backend.application.options.dhan_reconciliation_reader import (
        BrokerReconciliationUnavailable,
    )

    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="missing-broker-order-request-0001")
    reserve_postgres_premium(engine, **args, premium_rupees=14900)
    correlation = _verified_test_claim(engine, args, monkeypatch)

    class MissingOrderClient:
        def get_fund_limits(self):
            return {"status": "success", "data": {"dhanClientId": account}}

        def get_order_list(self):
            return {"status": "success", "data": []}

        def get_positions(self):
            return {"status": "success", "data": []}

    # Unbound claims must fail before any broker order-book read.
    with pytest.raises(PostgresReservationRejected, match="broker order identity mismatch"):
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
    first = reserve_postgres_premium(engine, **args, premium_rupees=15000)
    restarted = create_engine(os.environ["QUANTGRID_TEST_POSTGRES_URL"])
    try:
        replay = reserve_postgres_premium(restarted, **args, premium_rupees=15000)
        assert replay["replayed"] is True
        assert replay["reservation_id"] == first["reservation_id"]
        with pytest.raises(PostgresReservationRejected, match="legacy reservation transition disabled"):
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
        return reserve_postgres_premium(engine, **args, premium_rupees=15000)
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(reserve, range(10)))
    assert len({result["reservation_id"] for result in results}) == 1
    assert sum(not result["replayed"] for result in results) == 1


@pytest.mark.parametrize("outage", ["timeout", "failure_response"])
def test_reconciliation_outage_retains_exposure_across_restart(pg, monkeypatch, outage):
    """Simulated read-only broker outage must never free reserved exposure."""
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key="outage-restart-request-0001")
    reserve_postgres_premium(engine, **args, premium_rupees=15000)
    correlation = _verified_test_claim(engine, args, monkeypatch)

    class OfflineBroker:
        def get_fund_limits(self):
            if outage == "failure_response":
                return {"status": "failure", "data": {}}
            raise TimeoutError("simulated offline broker")

        def get_order_list(self):
            pytest.fail("Must not reconcile without authenticated identity")

    from Backend.application.options.dhan_account_identity import DhanIdentityUnavailable
    with pytest.raises(DhanIdentityUnavailable):
        release_postgres_rejected_order(
            engine, **args, broker_order_id="fake-outage-order",
            security_id="12345", sdk_client=OfflineBroker(),
            configured_client_id=account)
    restarted = create_engine(os.environ["QUANTGRID_TEST_POSTGRES_URL"])
    try:
        replay = reserve_postgres_premium(restarted, **args, premium_rupees=15000)
        assert replay["state"] == "unknown"
        assert replay["replayed"] is True
        with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
            reserve_postgres_premium(
                restarted, broker_account_id=account, actor_id="other",
                key="outage-second-request-0002", premium_rupees=1)
    finally:
        restarted.dispose()


def test_legacy_submission_intent_cannot_mutate_reservation(pg):
    from Backend.application.options.live_submission_intent import claim_submission_intent
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader", key=uuid4().hex)
    reserve_postgres_premium(engine, **args, premium_rupees=15000)

    def attempt(_):
        with pytest.raises(PostgresReservationRejected, match="legacy submission claim disabled"):
            claim_submission_intent(engine, **args)

    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(attempt, range(10)))
    assert reserve_postgres_premium(engine, **args, premium_rupees=15000)["state"] == "reserved"
    with engine.connect() as conn:
        assert conn.execute(text("""
            SELECT count(*) FROM option_live_submission_intents i
            JOIN option_live_pg_reservations r ON r.id=i.reservation_id
            WHERE r.broker_account_id=:account
        """), {"account": account}).scalar_one() == 0


@pytest.mark.parametrize("scenario", ["partial_fill", "duplicate_order", "invalid_quantity", "negative_fill", "boolean_fill", "missing_fill", "conflicting_fill", "alternate_only", "stale_evidence"])
def test_simulated_ambiguous_or_partial_fill_retains_cap(pg, scenario, monkeypatch):
    from Backend.application.options.dhan_reconciliation_reader import (
        BrokerReconciliationUnavailable,
    )

    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader",
                key=uuid4().hex)
    reserve_postgres_premium(engine, **args, premium_rupees=15000)
    correlation = _verified_test_claim(engine, args, monkeypatch)

    class FakeBroker:
        def get_fund_limits(self):
            return {"status": "success", "data": {"dhanClientId": account}}

        def get_order_list(self):
            order = dict(orderId="fake-order", securityId="12345", orderStatus="CANCELLED", filledQty=1,
                         dhanClientId=account, correlationId=correlation, quantity=100, price=150,
                         transactionType="BUY", exchangeSegment="NSE_FNO", productType="INTRADAY", orderType="LIMIT")
            if scenario == "invalid_quantity":
                order["filledQty"] = "0"
            if scenario == "stale_evidence":
                order["filledQty"] = 0
            if scenario == "negative_fill":
                order["filledQty"] = -1
            elif scenario == "boolean_fill":
                order["filledQty"] = False
            elif scenario == "missing_fill":
                del order["filledQty"]
            elif scenario == "conflicting_fill":
                order.update(filledQty=0, filled_qty=1)
            elif scenario == "alternate_only":
                del order["filledQty"]
                order["filled_qty"] = 0
            rows = [order, dict(order)] if scenario == "duplicate_order" else [order]
            return {"status": "success", "data": rows}

        def get_positions(self):
            return {"status": "success", "data": []}

    from Backend.application.options.live_verified_recovery import reconcile_verified
    broker = FakeBroker()
    if scenario != "duplicate_order":
        reconcile_verified(engine, **args, sdk_client=broker, configured_client_id=account)
    if scenario == "stale_evidence":
        from Backend.application.options import dhan_reconciliation_reader
        ticks = iter([0, 16])
        monkeypatch.setattr(dhan_reconciliation_reader, "monotonic", lambda: next(ticks))
    error = (PostgresReservationRejected, BrokerReconciliationUnavailable)
    with pytest.raises(error):
        release_postgres_rejected_order(
            engine, **args, broker_order_id="fake-order", security_id="12345",
            sdk_client=FakeBroker(), configured_client_id=account)
    replay = reserve_postgres_premium(engine, **args, premium_rupees=15000)
    assert replay["state"] == ("unknown" if scenario == "duplicate_order" else "submitted")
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
    reserve_postgres_premium(engine, **args, premium_rupees=14998.75)
    contract = _mock_approved_contract(monkeypatch, 65)
    claim_args = dict(args, **contract, quantity=65, limit_price=230.75)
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
                securityId="12345", quantity=65, price=230.75, transactionType="BUY",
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
        assert reserve_postgres_premium(restarted, **args, premium_rupees=14998.75)["state"] == ("submitted" if accepted else "unknown")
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
    reserve_postgres_premium(engine, **args, premium_rupees=15000)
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
claim_verified(engine, **args, quantity=100, limit_price=150)
os._exit(73)
"""
    import json
    result = subprocess.run([sys.executable, "-c", child, json.dumps(dict(args, **contract))],
                            timeout=30, capture_output=True)
    assert result.returncode == 73, result.stderr.decode(errors="replace")
    assert reserve_postgres_premium(engine, **args, premium_rupees=15000)["state"] == "unknown"
    with pytest.raises(PostgresReservationRejected, match="claim unavailable"):
        claim_verified(engine, **args, **contract, quantity=100, limit_price=150)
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


def _verified_test_claim(engine, args, monkeypatch):
    from Backend.application.options.live_verified_recovery import claim_verified
    with engine.connect() as conn:
        premium = conn.execute(text("SELECT premium_rupees FROM option_live_pg_reservations WHERE broker_account_id=:account AND idem_key=:key"), {"account": args["broker_account_id"], "key": args["key"]}).scalar_one()
    return claim_verified(engine, **args, **_mock_approved_contract(monkeypatch, 100),
                          quantity=100, limit_price=premium / 100)


def test_legacy_binding_and_transition_rejected(pg):
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader", key=uuid4().hex)
    reserve_postgres_premium(engine, **args, premium_rupees=15000)
    with pytest.raises(PostgresReservationRejected, match="legacy broker binding disabled"):
        bind_postgres_broker_order(engine, **args, broker_order_id="fake", security_id="12345")
    with pytest.raises(PostgresReservationRejected, match="legacy reservation transition disabled"):
        transition_postgres_reservation(engine, **args, expected_state="reserved", next_state="unknown")
    assert reserve_postgres_premium(engine, **args, premium_rupees=15000)["state"] == "reserved"


@pytest.mark.parametrize("scenario", ["zero_fill", "wrong_price", "wrong_quantity", "wrong_correlation", "duplicate_order", "outage", "legacy_missing_fingerprint", "concurrent_release"])
def test_verified_release_capital(pg, monkeypatch, scenario):
    from Backend.application.options.live_verified_recovery import reconcile_verified
    from Backend.application.options.dhan_reconciliation_reader import BrokerReconciliationUnavailable
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader", key=uuid4().hex)
    reserve_postgres_premium(engine, **args, premium_rupees=15000)
    correlation = _verified_test_claim(engine, args, monkeypatch)

    class Broker:
        reads = 0
        order = dict(dhanClientId=account, correlationId=correlation,
                     securityId="12345", quantity=100, price=150,
                     transactionType="BUY", exchangeSegment="NSE_FNO",
                     productType="INTRADAY", orderType="LIMIT",
                     orderId="verified-release", orderStatus="CANCELLED", filledQty=0)

        def get_fund_limits(self):
            return {"status": "success", "data": {"dhanClientId": account}}

        def get_order_list(self):
            self.reads += 1
            if self.reads and getattr(self, "offline", False):
                raise TimeoutError("simulated outage")
            rows = [dict(self.order)]
            if getattr(self, "duplicate", False):
                rows.append(dict(self.order))
            return {"status": "success", "data": rows}

        def get_positions(self):
            return {"status": "success", "data": []}

    broker = Broker()
    reconcile_verified(engine, **args, sdk_client=broker, configured_client_id=account)
    if scenario == "wrong_price":
        broker.order["price"] = 51
    elif scenario == "wrong_quantity":
        broker.order["quantity"] = 200
    elif scenario == "wrong_correlation":
        broker.order["correlationId"] = "unrelated"
    elif scenario == "duplicate_order":
        broker.duplicate = True
    elif scenario == "outage":
        broker.offline = True
    elif scenario == "legacy_missing_fingerprint":
        with engine.begin() as conn:
            conn.execute(text("""DELETE FROM option_live_order_fingerprints WHERE reservation_id IN
                (SELECT id FROM option_live_pg_reservations WHERE broker_account_id=:account)"""),
                {"account": account})
    release_args = dict(args, broker_order_id="verified-release", security_id="12345",
                        sdk_client=broker, configured_client_id=account)
    broker.reads = 0
    if scenario in ("zero_fill", "concurrent_release"):
        def release(_):
            try:
                return release_postgres_rejected_order(engine, **release_args)["state"]
            except PostgresReservationRejected:
                return None
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(release, range(5 if scenario == "concurrent_release" else 1)))
        assert results.count("released") == 1
        assert broker.reads == 1
        with pytest.raises(PostgresReservationRejected):
            release_postgres_rejected_order(engine, **release_args)
        assert broker.reads == 1
        assert reserve_postgres_premium(engine, broker_account_id=account, actor_id="other",
                                       key=uuid4().hex, premium_rupees=15000)["state"] == "reserved"
    else:
        with pytest.raises((PostgresReservationRejected, BrokerReconciliationUnavailable)):
            release_postgres_rejected_order(engine, **release_args)
        assert broker.reads == (0 if scenario == "legacy_missing_fingerprint" else 1)
        assert reserve_postgres_premium(engine, **args, premium_rupees=15000)["state"] == "submitted"
        with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
            reserve_postgres_premium(engine, broker_account_id=account, actor_id="other",
                                     key=uuid4().hex, premium_rupees=1)


@pytest.mark.parametrize("bound", [False, True])
def test_previous_day_claim_retains_exposure(pg, monkeypatch, bound):
    from Backend.application.options.live_verified_recovery import reconcile_verified
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader", key=uuid4().hex)
    reserve_postgres_premium(engine, **args, premium_rupees=15000)
    correlation = _verified_test_claim(engine, args, monkeypatch)

    class Broker:
        def get_fund_limits(self):
            return {"status": "success", "data": {"dhanClientId": account}}

        def get_order_list(self):
            return {"status": "success", "data": [
                dict(dhanClientId=account, correlationId=correlation,
                     securityId="12345", quantity=100, price=150,
                     transactionType="BUY", exchangeSegment="NSE_FNO",
                     productType="INTRADAY", orderType="LIMIT",
                     orderId="previous-day-order", orderStatus="CANCELLED", filledQty=0)]}

        def get_positions(self):
            return {"status": "success", "data": []}

    broker = Broker()
    recovery = dict(args, sdk_client=broker, configured_client_id=account)
    if bound:
        reconcile_verified(engine, **recovery)
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE option_live_submission_intents SET created_at=clock_timestamp()-interval '1 day'
            WHERE reservation_id IN (SELECT id FROM option_live_pg_reservations
                                      WHERE broker_account_id=:account)
        """), {"account": account})
    with pytest.raises(PostgresReservationRejected, match="historical correlation lookup unavailable"):
        reconcile_verified(engine, **recovery)
    with pytest.raises(PostgresReservationRejected, match="cross-day release"):
        release_postgres_rejected_order(engine, **recovery,
            broker_order_id="previous-day-order", security_id="12345")
    assert reserve_postgres_premium(engine, **args, premium_rupees=15000)["state"] == (
        "submitted" if bound else "unknown")
    with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
        reserve_postgres_premium(engine, broker_account_id=account, actor_id="other",
                                 key=uuid4().hex, premium_rupees=1)


def test_recovery_rejects_midnight_during_broker_read(pg, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from Backend.application.options import live_verified_recovery as recovery
    engine, account = pg
    args = dict(broker_account_id=account, actor_id="trader", key=uuid4().hex)
    reserve_postgres_premium(engine, **args, premium_rupees=15000)
    correlation = _verified_test_claim(engine, args, monkeypatch)
    ist = timezone(timedelta(hours=5, minutes=30))
    before = datetime.now(ist).replace(hour=23, minute=59, second=59)
    after = before + timedelta(seconds=2)
    moments = iter([before, after])

    class Clock:
        @staticmethod
        def now(tz):
            return next(moments).astimezone(tz)

    class Broker:
        def get_fund_limits(self):
            return {"status": "success", "data": {"dhanClientId": account}}

        def get_order_list(self):
            return {"status": "success", "data": [
                dict(dhanClientId=account, correlationId=correlation,
                     securityId="12345", quantity=100, price=150,
                     transactionType="BUY", exchangeSegment="NSE_FNO",
                     productType="INTRADAY", orderType="LIMIT",
                     orderId="midnight-order", orderStatus="CANCELLED", filledQty=0)]}

    monkeypatch.setattr(recovery, "datetime", Clock)
    with pytest.raises(PostgresReservationRejected, match="stale or cross-day broker evidence"):
        recovery.reconcile_verified(engine, **args, sdk_client=Broker(),
                                    configured_client_id=account)
    assert reserve_postgres_premium(engine, **args, premium_rupees=15000)["state"] == "unknown"
    with pytest.raises(PostgresReservationRejected, match="cap exceeded"):
        reserve_postgres_premium(engine, broker_account_id=account, actor_id="other",
                                 key=uuid4().hex, premium_rupees=1)
