"""Operator-only publication of independently approved master candidates."""
import hashlib
import json
import os
import stat
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from . import trusted_master_store as store
from .master_snapshot import _canonical_bytes
from .master_approval_evidence import verify_approval

IST = timezone(timedelta(hours=5, minutes=30))


def approved_bundle(candidate, *, independent_digest, independent_date, signature):
    today = datetime.now(IST).date().isoformat()
    if (not isinstance(candidate, dict) or candidate.get("approved") is not False
            or candidate.get("acquired_date") != today or independent_date != today):
        raise ValueError("current unapproved candidate required")
    rows = candidate.get("rows")
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise ValueError("invalid candidate rows")
    digest = hashlib.sha256(_canonical_bytes(rows)).hexdigest()
    if digest != independent_digest or digest != candidate.get("candidate_sha256"):
        raise ValueError("independent approval mismatch")
    verify_approval(public_key=store.load_approval_public_key(), signature=signature,
                    digest=digest, snapshot_date=today, as_of=datetime.now(IST).date())
    payload = json.dumps(dict(rows=rows, sha256=digest, snapshot_date=today, signature=signature.hex()),
                         sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(payload) > store.MAX_BYTES:
        raise ValueError("approved bundle too large")
    return payload


def publish_approved(candidate, *, independent_digest, independent_date, signature):
    """Only invoke from a privileged operator workflow, never an API request."""
    if os.geteuid() != 0:
        raise PermissionError("root operator required")
    payload = approved_bundle(candidate, independent_digest=independent_digest,
                              independent_date=independent_date, signature=signature)
    directory = os.open(store.ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    temporary = ".candidate-" + uuid4().hex
    created = False
    try:
        info = os.fstat(directory)
        if info.st_uid != 0 or info.st_mode & 0o022 or not stat.S_ISDIR(info.st_mode):
            raise PermissionError("unsafe publication directory")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=directory)
        created = True
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, "approved.json", src_dir_fd=directory, dst_dir_fd=directory)
        created = False
        os.fsync(directory)
    finally:
        try:
            if created:
                os.unlink(temporary, dir_fd=directory)
        finally:
            os.close(directory)
