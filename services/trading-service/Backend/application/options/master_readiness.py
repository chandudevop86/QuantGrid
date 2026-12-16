"""Read-only approved master readiness. No broker or publication calls."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from .trusted_master_store import load_trusted_master
from .master_snapshot import _canonical_bytes
from .contract_master_verification import verify_nifty_option_contract
from .live_postgres_reservation import PostgresReservationRejected

IST = timezone(timedelta(hours=5, minutes=30))


def readiness():
    result = {"name": "trusted_option_master", "ok": False}
    try:
        rows, digest, snapshot_date = load_trusted_master()
    except PostgresReservationRejected:
        return dict(result, reason="master_missing_or_unsafe")
    today = datetime.now(IST).date()
    if snapshot_date != today.isoformat():
        return dict(result, reason="master_stale")
    try:
        if not isinstance(rows, list) or not rows or hashlib.sha256(_canonical_bytes(rows)).hexdigest() != digest:
            return dict(result, reason="master_integrity_failed")
        seen = set()
        sides = set()
        for row in rows:
            security = row["security_id"]
            if not isinstance(security, str) or not security.isascii() or not security.isdigit() or not 0 < int(security) or len(security) > 20 or security in seen:
                raise ValueError("invalid security")
            verify_nifty_option_contract(master_row=row, security_id=security,
                expiry=row["expiry"], strike=row["strike"], side=row["side"],
                lot_size=row["lot_size"], as_of=today)
            seen.add(security)
            sides.add(row["side"])
        if sides != {"CE", "PE"}:
            raise ValueError("incomplete master")
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return dict(result, reason="master_invalid")
    return dict(result, ok=True, reason="master_current")


if __name__ == "__main__":
    report = readiness()
    print(json.dumps(report))
    raise SystemExit(0 if report["ok"] else 1)
