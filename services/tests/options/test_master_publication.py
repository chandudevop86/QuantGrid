import hashlib
import json
from datetime import datetime, timedelta, timezone
import pytest
from Backend.application.options.master_publication import approved_bundle, publish_approved
from Backend.application.options.master_snapshot import _canonical_bytes


def candidate():
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()
    rows = [{"security_id": "12345", "underlying": "NIFTY"}]
    digest = hashlib.sha256(_canonical_bytes(rows)).hexdigest()
    return dict(rows=rows, candidate_sha256=digest, acquired_date=today, approved=False), digest, today


def test_approved_bundle_matches_independent_digest():
    c, digest, today = candidate()
    assert json.loads(approved_bundle(c, independent_digest=digest, independent_date=today))["sha256"] == digest


@pytest.mark.parametrize("case", ["tamper", "wrong_digest", "stale", "already_approved"])
def test_reject_unapproved_evidence(case):
    c, digest, today = candidate()
    if case == "tamper":
        c["rows"][0]["security_id"] = "999"
    if case == "wrong_digest":
        digest = "0" * 64
    if case == "stale":
        today = "2000-01-01"
    if case == "already_approved":
        c["approved"] = True
    with pytest.raises(ValueError):
        approved_bundle(c, independent_digest=digest, independent_date=today)


def test_nonroot_cannot_publish(monkeypatch):
    monkeypatch.setattr("os.geteuid", lambda: 1000)
    c, digest, today = candidate()
    with pytest.raises(PermissionError):
        publish_approved(c, independent_digest=digest, independent_date=today)
