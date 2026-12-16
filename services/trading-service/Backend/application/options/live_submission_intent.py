"""Retired unverified submission claim; use live_verified_recovery.claim_verified."""
from .live_postgres_reservation import PostgresReservationRejected


def claim_submission_intent(engine, *, broker_account_id, actor_id, key):
    """Fail closed before any database mutation; legacy callers must migrate."""
    raise PostgresReservationRejected("legacy submission claim disabled")
