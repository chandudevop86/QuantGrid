"""Token-owned inference lease, independent of API initialization."""
import os
import fcntl
import stat
from contextlib import contextmanager
from uuid import uuid4
from time import monotonic
from fastapi import HTTPException

@contextmanager
def redis_lease():
    """Cross-process best-effort lease; fail closed on Redis acquisition failure."""
    import redis
    token = uuid4().hex
    key = "quantgrid:ai:inference:v1"
    client = None
    started = monotonic()
    try:
        client = redis.Redis.from_url(os.environ["QUANTGRID_AI_RATE_REDIS_URL"],
                                      socket_timeout=2, socket_connect_timeout=2)
        acquired = client.set(key, token, nx=True, ex=120)
    except Exception:
        if client is not None:
            client.close()
        raise HTTPException(503, "Research concurrency guard unavailable") from None
    try:
        if acquired is not True:
            raise HTTPException(429, "Research busy")
        try:
            yield
            # Never publish a result after ownership was lost or the lease expired.
            try:
                owned = client.get(key) in (token, token.encode())
                if not owned or monotonic() - started >= 110:
                    raise ValueError("lease lost")
            except Exception:
                raise HTTPException(503, "Research concurrency guard lost") from None
        finally:
            try:
                client.eval("if redis.call('GET',KEYS[1])==ARGV[1] then return redis.call('DEL',KEYS[1]) else return 0 end", 1, key, token)
            except Exception:
                # Retain the lease until expiry if release cannot be confirmed.
                pass
    finally:
        client.close()



@contextmanager
def inference_lease():
    """Serialize cooperating workers on one Linux host, even if Redis loses state."""
    path = os.getenv("QUANTGRID_AI_HOST_LOCK_PATH", "/var/lib/quantgrid/ai-inference.lock")
    fd = None
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise OSError("unsafe lock file")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        if fd is not None:
            os.close(fd)
        raise HTTPException(429, "Research busy") from None
    except OSError:
        if fd is not None:
            os.close(fd)
        raise HTTPException(503, "Research host guard unavailable") from None
    try:
        with redis_lease():
            yield
    finally:
        os.close(fd)
