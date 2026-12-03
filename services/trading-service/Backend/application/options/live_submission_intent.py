"""Database-only submission claim foundation. No broker calls or authorization."""
from uuid import uuid4

from sqlalchemy import text

from .live_postgres_reservation import (
    PostgresReservationRejected, _lock_reservation,
)


def claim_submission_intent(engine, *, broker_account_id, actor_id, key):
    """Commit unknown state and one immutable claim before any external attempt.

    A repeated claim always fails, including after a restart. This primitive
    is not wired to execution and does not authorize any live order.
    """
    if engine.dialect.name != "postgresql":
        raise PostgresReservationRejected("PostgreSQL required")
    if any(not isinstance(v, str) or not v.strip()
           for v in (broker_account_id, actor_id, key)) or not 16 <= len(key) <= 128:
        raise PostgresReservationRejected("invalid reservation identity")
    submission_id = str(uuid4())
    with engine.begin() as connection:
        row = _lock_reservation(connection, broker_account_id=broker_account_id,
                                actor_id=actor_id, key=key)
        if row.state != "reserved":
            raise PostgresReservationRejected("submission claim unavailable")
        if connection.execute(text("""
            SELECT reservation_id FROM option_live_pg_order_bindings
            WHERE reservation_id=:id
        """), {"id": row.id}).first() is not None:
            raise PostgresReservationRejected("existing broker binding")
        connection.execute(text("""
            INSERT INTO option_live_submission_intents (reservation_id, submission_id)
            VALUES (:id, CAST(:submission AS UUID))
        """), {"id": row.id, "submission": submission_id})
        connection.execute(text("""
            UPDATE option_live_pg_reservations SET state='unknown' WHERE id=:id
        """), {"id": row.id})
    return {"reservation_id": row.id, "submission_id": submission_id, "state": "unknown"}
