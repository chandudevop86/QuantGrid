"""Read operator-approved normalized master data; never trust request input."""
import json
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
    """Approval digest must be independently verified by an operator."""
    try:
        directory = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(directory)
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError("unsafe master directory")
            bundle = json.loads(_read(directory, "approved.json", MAX_BYTES))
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
