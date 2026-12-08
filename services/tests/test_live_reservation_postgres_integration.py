"""Run migration operations against real, isolated PostgreSQL without broker calls."""
import importlib.util
import os
from pathlib import Path

import pytest
import sqlalchemy as sa

ROOT = Path(__file__).resolve().parents[2]
REVISION = ROOT / "alembic/versions/0009_option_live_reservations.py"


def test_real_postgres_reservation_migration():
    url = os.environ.get("QUANTGRID_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("isolated PostgreSQL URL required")
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = sa.create_engine(url)
    assert engine.dialect.name == "postgresql"
    spec = importlib.util.spec_from_file_location("reservation_revision_0009", REVISION)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    with engine.begin() as conn:
        operations = Operations(MigrationContext.configure(conn))
        original_op = revision.op
        revision.op = operations
        try:
            revision.upgrade()
        finally:
            revision.op = original_op
        inspector = sa.inspect(conn)
        assert set(("option_live_account_locks", "option_live_pg_reservations", "option_live_pg_order_bindings")).issubset(inspector.get_table_names())
        conn.execute(sa.text("INSERT INTO option_live_account_locks (broker_account_id) VALUES ('ci-only')"))
        conn.execute(sa.text("""INSERT INTO option_live_pg_reservations
          (broker_account_id, actor_id, idem_key, premium_rupees, state)
          VALUES ('ci-only','actor','key',5000,'reserved')"""))
        # A duplicate idempotency key must fail at the database level.
        with pytest.raises(sa.exc.IntegrityError):
            with conn.begin_nested():
                conn.execute(sa.text("""INSERT INTO option_live_pg_reservations
                  (broker_account_id, actor_id, idem_key, premium_rupees, state)
                  VALUES ('ci-only','actor','key',100,'reserved')"""))
        with pytest.raises(sa.exc.IntegrityError):
            with conn.begin_nested():
                conn.execute(sa.text("""INSERT INTO option_live_pg_reservations
                  (broker_account_id, actor_id, idem_key, premium_rupees, state)
                  VALUES ('ci-only','actor','bad',-1,'reserved')"""))
        assert conn.execute(sa.text("SELECT count(*) FROM option_live_pg_reservations")).scalar_one() == 1
        # Upgrade an existing reservation, preserving its evidence.
        for name in ("0010_option_submission_intent", "0011_verified_order_identity"):
            spec = importlib.util.spec_from_file_location(name, REVISION.parent / (name + ".py"))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.op = operations
            module.upgrade()
            with pytest.raises(RuntimeError):
                module.downgrade()
        rid = conn.execute(sa.text("SELECT id FROM option_live_pg_reservations")).scalar_one()
        conn.execute(sa.text("INSERT INTO option_live_submission_intents(reservation_id,submission_id) VALUES (:id,gen_random_uuid())"), {"id": rid})
        for quantity, price in ((0, 50), (100, 0)):
            with pytest.raises(sa.exc.IntegrityError):
                with conn.begin_nested():
                    conn.execute(sa.text("INSERT INTO option_live_order_fingerprints VALUES (:id,'ci-correlation','12345',:qty,:price)"), {"id": rid, "qty": quantity, "price": price})
        conn.execute(sa.text("INSERT INTO option_live_order_fingerprints VALUES (:id,'ci-correlation','12345',100,50)"), {"id": rid})
        with pytest.raises(sa.exc.IntegrityError):
            with conn.begin_nested():
                conn.execute(sa.text("INSERT INTO option_live_order_fingerprints VALUES (:id,'other-correlation','12345',100,50)"), {"id": rid})
        assert conn.execute(sa.text("SELECT premium_rupees FROM option_live_pg_reservations WHERE id=:id"), {"id": rid}).scalar_one() == 5000

        for statement in (
            "UPDATE option_live_order_fingerprints SET quantity=200",
            "DELETE FROM option_live_order_fingerprints",
            "TRUNCATE option_live_order_fingerprints",
        ):
            with pytest.raises(sa.exc.IntegrityError, match="Recovery fingerprint is immutable"):
                with conn.begin_nested():
                    conn.execute(sa.text(statement))
        assert conn.execute(sa.text(
            "SELECT quantity FROM option_live_order_fingerprints WHERE reservation_id=:id"
        ), {"id": rid}).scalar_one() == 100

    engine.dispose()
