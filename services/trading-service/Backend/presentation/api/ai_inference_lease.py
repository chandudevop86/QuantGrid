"""Token-owned inference lease, independent of API initialization."""
import os
from contextlib import contextmanager
from uuid import uuid4
from fastapi import HTTPException

@contextmanager
def inference_lease():
    """Cross-process best-effort lease; fail closed on Redis acquisition failure."""
    import redis
    token = uuid4().hex
    key = "quantgrid:ai:inference:v1"
    client = None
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
        finally:
            try:
                client.eval("if redis.call('GET',KEYS[1])==ARGV[1] then return redis.call('DEL',KEYS[1]) else return 0 end", 1, key, token)
            except Exception:
                # Retain the lease until expiry if release cannot be confirmed.
                pass
    finally:
        client.close()


