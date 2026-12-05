"""Detached Ed25519 approval verification; no signing or publication authority."""
import re
from datetime import date
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def approval_message(digest: str, snapshot_date: str) -> bytes:
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("invalid approval digest")
    if not isinstance(snapshot_date, str) or date.fromisoformat(snapshot_date).isoformat() != snapshot_date:
        raise ValueError("invalid approval date")
    return f"quantgrid:option-master:approval:v1\n{snapshot_date}\n{digest}\n".encode("ascii")


def verify_approval(*, public_key: bytes, signature: bytes, digest: str,
                    snapshot_date: str, as_of: date) -> None:
    """Verify evidence against an independently provisioned public key."""
    message = approval_message(digest, snapshot_date)
    if type(as_of) is not date or snapshot_date != as_of.isoformat():
        raise ValueError("approval is not current")
    if type(public_key) is not bytes or len(public_key) != 32:
        raise ValueError("invalid approval public key")
    if type(signature) is not bytes or len(signature) != 64:
        raise ValueError("invalid approval signature")
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, message)
    except InvalidSignature:
        raise ValueError("approval signature verification failed") from None
