from datetime import date, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from Backend.application.options.master_approval_evidence import approval_message, verify_approval


@pytest.mark.parametrize("case", ["valid", "wrong_key", "tampered_digest", "tampered_date", "stale", "bad_signature", "missing_key"])
def test_approval_evidence(case):
    today = date.today()
    day = today.isoformat()
    digest = "a" * 64
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    signature = key.sign(approval_message(digest, day))
    args = dict(public_key=public, signature=signature, digest=digest, snapshot_date=day, as_of=today)
    if case == "wrong_key":
        args["public_key"] = Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    elif case == "tampered_digest":
        args["digest"] = "b" * 64
    elif case == "tampered_date":
        args["snapshot_date"] = (today + timedelta(days=1)).isoformat()
        args["as_of"] = today + timedelta(days=1)
    elif case == "stale":
        args["as_of"] = today + timedelta(days=1)
    elif case == "bad_signature":
        args["signature"] = bytes([signature[0] ^ 1]) + signature[1:]
    elif case == "missing_key":
        args["public_key"] = b""
    if case == "valid":
        verify_approval(**args)
    else:
        with pytest.raises(ValueError):
            verify_approval(**args)
