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
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_nlink != 1:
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
            approval = json.loads(_read(directory, "approval.json", 4096))
            rows = json.loads(_read(directory, "rows.json", MAX_BYTES))
            return rows, approval["sha256"], approval["snapshot_date"]
        finally:
            os.close(directory)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise PostgresReservationRejected("trusted master unavailable") from None
