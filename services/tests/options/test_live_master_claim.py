"""Internal contract gate tests; no database or broker calls."""
from uuid import uuid4
import hashlib
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from Backend.application.options import live_verified_recovery as recovery


@pytest.mark.parametrize("side", ["CE", "PE"])
@pytest.mark.parametrize("case", ["valid", "wrong_lot", "fractional_lot", "stale", "tampered", "wrong_underlying", "expired", "duplicate"])
def test_master_claim_gate(monkeypatch, side, case):
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    expiry = (today + timedelta(days=7)).isoformat()
    rows = [dict(security_id="12345", underlying="NIFTY", segment="NSE_FNO",
                 expiry=expiry, strike=23000, side=side, lot_size=65)]
    if case == "wrong_underlying":
        rows[0]["underlying"] = "BANKNIFTY"
    if case == "expired":
        expiry = (today - timedelta(days=1)).isoformat()
        rows[0]["expiry"] = expiry
    if case == "duplicate":
        rows.append(dict(rows[0]))
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":"),
                                      ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    if case == "tampered":
        rows[0]["strike"] = 23100
    claim = Mock(return_value="correlation")
    monkeypatch.setattr(recovery, "_persist_verified_claim", claim)
    from Backend.application.options import trusted_master_store
    monkeypatch.setattr(trusted_master_store, "load_trusted_master", lambda: (rows, digest, (today - timedelta(days=1)).isoformat() if case == "stale" else today.isoformat()))
    request_id = uuid4().hex
    args = dict(broker_account_id="test", actor_id="actor", key=request_id,
                security_id="12345", expiry=expiry, strike=23000, side=side,
                lot_size=75 if case == "wrong_lot" else 65,
                quantity=66 if case == "fractional_lot" else 65,
                limit_price=50)
    if case == "valid":
        assert recovery.claim_verified(None, **args) == "correlation"
        claim.assert_called_once_with(None, broker_account_id="test", actor_id="actor",
            key=request_id, security_id="12345", quantity=65, limit_price=50)
    else:
        with pytest.raises(recovery.Rejected):
            recovery.claim_verified(None, **args)
        claim.assert_not_called()


def test_missing_master_never_reaches_persistence(monkeypatch):
    from Backend.application.options import trusted_master_store
    def unavailable():
        raise recovery.Rejected("master unavailable")
    monkeypatch.setattr(trusted_master_store, "load_trusted_master", unavailable)
    persist = Mock()
    monkeypatch.setattr(recovery, "_persist_verified_claim", persist)
    with pytest.raises(recovery.Rejected, match="master unavailable"):
        recovery.claim_verified(None, broker_account_id="test", actor_id="actor",
            key=uuid4().hex, security_id="12345", expiry="2027-01-01",
            strike=23000, side="CE", lot_size=65, quantity=65, limit_price=50)
    persist.assert_not_called()
