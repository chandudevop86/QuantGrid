import hashlib
import json
from datetime import datetime, timedelta, timezone
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from Backend.application.options.master_approval_evidence import approval_message

KEY = Ed25519PrivateKey.generate()
PUBLIC = KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)

def sign(digest, day):
    return KEY.sign(approval_message(digest, day))


from Backend.application.options.master_publication import approved_bundle, publish_approved
from Backend.application.options.master_snapshot import _canonical_bytes


def candidate():
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()
    rows = [{"security_id": "12345", "underlying": "NIFTY"}]
    digest = hashlib.sha256(_canonical_bytes(rows)).hexdigest()
    return dict(rows=rows, candidate_sha256=digest, acquired_date=today, approved=False), digest, today


def test_approved_bundle_matches_independent_digest(isolated_store):
    c, digest, today = candidate()
    assert json.loads(approved_bundle(c, independent_digest=digest, independent_date=today, signature=sign(digest, today)))["sha256"] == digest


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
        approved_bundle(c, independent_digest=digest, independent_date=today, signature=sign(digest, today))


def test_nonroot_cannot_publish(monkeypatch):
    monkeypatch.setattr("os.geteuid", lambda: 1000)
    c, digest, today = candidate()
    with pytest.raises(PermissionError):
        publish_approved(c, independent_digest=digest, independent_date=today, signature=sign(digest, today))


@pytest.fixture
def isolated_store(monkeypatch, tmp_path):
    import os
    from Backend.application.options import trusted_master_store as store
    # Emulate root ownership only for the isolated test directory and files.
    # All filesystem operations (including rename and fsync) remain real.
    original = os.fstat
    # Patch only the modules under test, not process-wide os.fstat.
    from Backend.application.options import master_publication as publication
    class RootOwnedStat:
        def __init__(self, info):
            self._info = info
            self.st_uid = 0

        def __getattr__(self, name):
            return getattr(self._info, name)

    class TestOS:
        def __getattr__(self, name):
            return getattr(os, name)

        def fstat(self, fd):
            return RootOwnedStat(original(fd))

        def geteuid(self):
            return 0

    monkeypatch.setattr(store, "os", TestOS())
    monkeypatch.setattr(publication, "os", TestOS())
    monkeypatch.setattr(store, "ROOT", tmp_path)
    tmp_path.chmod(0o700)
    (tmp_path / 'approval-public.key').write_bytes(PUBLIC)
    (tmp_path / 'approval-public.key').chmod(0o644)
    return store


def test_concurrent_publication_never_mixes_snapshots(isolated_store):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    a, da, today = candidate()
    b = dict(a, rows=[{"security_id": "54321", "underlying": "NIFTY"}])
    db = hashlib.sha256(_canonical_bytes(b["rows"])).hexdigest()
    b["candidate_sha256"] = db
    publish_approved(a, independent_digest=da, independent_date=today, signature=sign(da, today))
    barrier = Barrier(5, timeout=10)
    def writer():
        barrier.wait()
        for i in range(40):
            c, digest = (a, da) if i % 2 else (b, db)
            publish_approved(c, independent_digest=digest, independent_date=today, signature=sign(digest, today))
    def reader():
        barrier.wait()
        for _ in range(100):
            rows, digest, observed = isolated_store.load_trusted_master()
            assert observed == today
            assert digest in {da, db}
            assert hashlib.sha256(_canonical_bytes(rows)).hexdigest() == digest
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(writer)] + [pool.submit(reader) for _ in range(4)]
        for future in futures:
            future.result(timeout=30)


def test_failed_replace_preserves_previous_bundle(isolated_store, monkeypatch):
    import os
    c, digest, today = candidate()
    publish_approved(c, independent_digest=digest, independent_date=today, signature=sign(digest, today))
    def fail(*args, **kwargs):
        raise OSError("simulated replace failure")
    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        publish_approved(c, independent_digest=digest, independent_date=today, signature=sign(digest, today))
    assert isolated_store.load_trusted_master() == (c["rows"], digest, today)
    assert sorted(x.name for x in isolated_store.ROOT.iterdir()) == ["approval-public.key", "approved.json"]


def test_unsigned_bundle_rejected(isolated_store):
    c, digest, today = candidate()
    (isolated_store.ROOT / "approved.json").write_text(json.dumps(
        dict(rows=c["rows"], sha256=digest, snapshot_date=today)))
    with pytest.raises(isolated_store.PostgresReservationRejected):
        isolated_store.load_trusted_master()


def test_forged_signature_rejected(isolated_store):
    c, digest, today = candidate()
    with pytest.raises(ValueError, match="signature"):
        publish_approved(c, independent_digest=digest, independent_date=today,
                         signature=b"\x00" * 64)


@pytest.mark.parametrize("field,value", [
    ("security_id", "99999"),
    ("underlying", "BANKNIFTY"),
    ("lot_size", 100),
    ("expiry", "2099-01-01"),
    ("strike", 25000),
    ("side", "PE"),
])
def test_signed_bundle_rejects_modified_rows(isolated_store, field, value):
    c, digest, today = candidate()
    publish_approved(c, independent_digest=digest, independent_date=today,
                     signature=sign(digest, today))
    path = isolated_store.ROOT / "approved.json"
    bundle = json.loads(path.read_text())
    bundle["rows"][0][field] = value
    path.write_text(json.dumps(bundle))
    with pytest.raises(isolated_store.PostgresReservationRejected):
        isolated_store.load_trusted_master()
