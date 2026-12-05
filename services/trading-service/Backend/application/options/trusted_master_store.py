"""Read operator-approved normalized master data; never trust request input."""
import json
import hashlib
from .master_snapshot import _canonical_bytes
from datetime import datetime, timedelta, timezone
from .master_approval_evidence import verify_approval
import os
import stat
from pathlib import Path
from .live_postgres_reservation import PostgresReservationRejected

ROOT = Path("/etc/quantgrid/trusted-master")
MAX_BYTES = 16 * 1024 * 1024


def _read(directory, name, limit):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                 dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_nlink not in (0, 1):
            raise ValueError("unsafe master file")
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("oversized master file")
        return data


def load_trusted_master():
    """Reject unsigned or stale master approval evidence."""
    try:
        directory = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(directory)
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError("unsafe master directory")
            bundle = json.loads(_read(directory, "approved.json", MAX_BYTES))
            rows = bundle["rows"]
            if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
                raise ValueError("invalid master rows")
            if hashlib.sha256(_canonical_bytes(rows)).hexdigest() != bundle["sha256"]:
                raise ValueError("master rows digest mismatch")
            key = _read(directory, "approval-public.key", 32)
            verify_approval(public_key=key, signature=bytes.fromhex(bundle["signature"]),
                            digest=bundle["sha256"], snapshot_date=bundle["snapshot_date"],
                            as_of=datetime.now(timezone(timedelta(hours=5, minutes=30))).date())
            return bundle["rows"], bundle["sha256"], bundle["snapshot_date"]
        finally:
            os.close(directory)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise PostgresReservationRejected("trusted master unavailable") from None


def load_approval_public_key():
    """Read a separately provisioned root-owned raw Ed25519 public key."""
    try:
        directory = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(directory)
            if info.st_uid != 0 or info.st_mode & 0o022 or not stat.S_ISDIR(info.st_mode):
                raise ValueError("unsafe approval key directory")
            key = _read(directory, "approval-public.key", 32)
            if len(key) != 32:
                raise ValueError("invalid approval public key")
            return key
        finally:
            os.close(directory)
    except (OSError, ValueError, TypeError):
        raise PostgresReservationRejected("approval public key unavailable") from None
