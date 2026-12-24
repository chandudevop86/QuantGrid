"""Independent same-host ingestion fence. Redis alone must never authorize production execution."""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from time import time

SUCCESS_TTL = 120
FAILURE_TTL = 86400
_TOKEN = re.compile(r"[0-9a-f]{32}")


def fence_directory() -> Path | None:
    configured = os.getenv("QUANTGRID_INGESTION_FENCE_DIR")
    if configured:
        return Path(configured)
    if os.getenv("QUANTGRID_ENV", "local").strip().lower() not in {
        "local", "dev", "development", "test",
    }:
        return Path("/var/lib/quantgrid/ingestion-fence")
    # Local development retains the legacy isolated Redis test path. All
    # production-like environments require the independent shared fence.
    return None


def redis_key(symbol: str, interval: str) -> str:
    return f"quantgrid:ingestion:outcome:v3:{symbol.upper()}:{interval}"


def _private_file(fd: int) -> bool:
    info = os.fstat(fd)
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077


@contextmanager
def _locked_marker(directory: Path, key: str, *, write: bool):
    if not directory.is_absolute():
        raise OSError("ingestion fence directory must be absolute")
    if write:
        directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise OSError("ingestion fence directory must be private and owner controlled")
    stem = hashlib.sha256(key.encode("utf-8")).hexdigest()
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    if write:
        flags |= os.O_CREAT
    fd = os.open(directory / (stem + ".lock"), flags, 0o600)
    try:
        if not _private_file(fd):
            raise OSError("ingestion fence lock must be private")
        # Readers must fail closed while a publication is in flight.
        fcntl.flock(fd, (fcntl.LOCK_EX if write else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        yield directory / (stem + ".json")
    finally:
        os.close(fd)


def _read_marker(path: Path) -> dict | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        if not _private_file(stream.fileno()):
            return None
        raw = stream.read(4097)
    if len(raw) > 4096:
        return None
    record = json.loads(raw)
    if not isinstance(record, dict):
        return None
    token = record.get("attempt_id")
    expiry = record.get("expires_at")
    if (
        type(record.get("healthy")) is not bool
        or not isinstance(token, str) or not _TOKEN.fullmatch(token)
        or type(expiry) not in (int, float) or not math.isfinite(expiry)
        or expiry <= time()
        or expiry - time() > (SUCCESS_TTL if record["healthy"] else FAILURE_TTL)
    ):
        return None
    return record


def _write_marker(path: Path, record: dict) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".ingestion-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(record, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def publish_fenced_outcome(directory: Path, redis, symbol: str, interval: str,
                           healthy: bool, attempt_id: str | None) -> bool:
    if not isinstance(attempt_id, str) or not _TOKEN.fullmatch(attempt_id):
        return False
    key = redis_key(symbol, interval)
    ttl = SUCCESS_TTL if healthy else FAILURE_TTL
    record = {"healthy": healthy, "attempt_id": attempt_id, "expires_at": time() + ttl}
    try:
        with _locked_marker(directory, key, write=True) as marker:
            if healthy:
                current = _read_marker(marker)
                # A superseded or unverifiable attempt must not restore readiness.
                if not current or current["healthy"] or current["attempt_id"] != attempt_id:
                    return False
                if not redis.set_json(key, record, ttl_seconds=ttl):
                    return False
                _write_marker(marker, record)
                return True
            # Durably invalidate the independent fence BEFORE touching Redis.
            # If Redis rejects the write, even another reader seeing its old
            # positive value must observe the closed fence.
            _write_marker(marker, record)
            return bool(redis.set_json(key, record, ttl_seconds=ttl))
    except BlockingIOError:
        # A competing publication is in progress; do not overwrite it.
        return False
    except Exception:
        # A filesystem error must not leave an independently readable Redis
        # success when we can still invalidate it. If both stores fail, any
        # previous confirmation remains bounded by its original expiry.
        try:
            redis.set_json(key, {"healthy": False}, ttl_seconds=FAILURE_TTL)
        except Exception:
            pass
        return False


def read_fenced_outcome(directory: Path, redis, symbol: str, interval: str) -> dict | None:
    key = redis_key(symbol, interval)
    try:
        with _locked_marker(directory, key, write=False) as marker:
            record = _read_marker(marker)
            if not record or not record["healthy"]:
                return record
            # Both independent publications must identify the same unexpired
            # attempt. Never accept a legacy or mismatched Redis success.
            if redis.get_json(key) == record and record["expires_at"] > time():
                return record
    except Exception:
        pass
    return None
