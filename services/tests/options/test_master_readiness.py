import hashlib
from datetime import datetime, timedelta, timezone
import pytest
from Backend.application.options import master_readiness as m
from Backend.application.options.master_snapshot import _canonical_bytes

@pytest.mark.parametrize("case,reason", [
    ("valid","master_current"), ("stale","master_stale"),
    ("tampered","master_integrity_failed"), ("duplicate","master_invalid"),
    ("missing","master_missing_or_unsafe"), ("wrong_lot","master_invalid")])
def test_readiness(monkeypatch, case, reason):
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    rows = [dict(security_id=str(12345+i), underlying="NIFTY", segment="NSE_FNO",
                 expiry=(today+timedelta(days=7)).isoformat(), strike=23000,
                 side=side, lot_size=65) for i, side in enumerate(("CE","PE"))]
    if case == "duplicate":
        rows.append(dict(rows[0]))
    if case == "wrong_lot":
        rows[0]["lot_size"] = 0
    digest = hashlib.sha256(_canonical_bytes(rows)).hexdigest()
    if case == "tampered":
        rows[0]["strike"] = 23100
    def load():
        if case == "missing":
            raise m.PostgresReservationRejected("missing")
        return rows, digest, (today-timedelta(days=1) if case=="stale" else today).isoformat()
    monkeypatch.setattr(m, "load_trusted_master", load)
    assert m.readiness() == dict(name="trusted_option_master", ok=case=="valid", reason=reason)
