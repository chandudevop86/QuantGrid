"""Opt-in admin-only research API; no execution or broker imports."""
import os
import json
import stat
from threading import BoundedSemaphore
from contextlib import contextmanager
from uuid import uuid4
import subprocess
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal
from datetime import datetime, timezone
from Backend.presentation.api.auth import current_user

router = APIRouter(prefix="/ai/research", tags=["AI research"])
_slot = BoundedSemaphore(1)



class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    language: Literal["en", "te"] = "en"


def authorize(user=Depends(current_user)):
    if user.role != "admin":
        raise HTTPException(403, "Research access restricted")
    if os.getenv("QUANTGRID_AI_RESEARCH_ENABLED") != "true":
        raise HTTPException(503, "Research disabled")
    try:
        import redis
        url = os.environ["QUANTGRID_AI_RATE_REDIS_URL"]
        with redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2) as client:
            count = client.eval(
                "local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],60) end; return n",
                1, f"quantgrid:ai:rate:v1:{int(user.id)}")
        if type(count) is not int or count < 1:
            raise ValueError("invalid rate response")
    except Exception:
        raise HTTPException(503, "Research rate limiter unavailable") from None
    if count > 5:
        raise HTTPException(429, "Research rate limit exceeded")
    return user


@contextmanager
def inference_lease():
    """Cross-process best-effort lease; fail closed on Redis acquisition failure."""
    import redis
    token = uuid4().hex
    key = "quantgrid:ai:inference:v1"
    try:
        client = redis.Redis.from_url(os.environ["QUANTGRID_AI_RATE_REDIS_URL"],
                                      socket_timeout=2, socket_connect_timeout=2)
        acquired = client.set(key, token, nx=True, ex=120)
    except Exception:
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


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: Literal["docs/architecture.md", "docs/StrategyRegistry.md", "docs/MarketRegime.md", "docs/TradeQuality.md", "docs/agents/quantgrid-ai-v1.md"]
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class Market(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    support_candidate: float
    resistance_candidate: float
    method: Literal["observed window low/high"]
    bars: int = Field(ge=20, le=60)
    latest_close: float
    as_of: str
    age_seconds: float = Field(ge=0)
    recent: bool
    pivot_support: float | None
    pivot_resistance: float | None


class ResearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    answer: str = Field(min_length=1, max_length=16000)
    limitations: list[str] = Field(max_length=22)
    sources: list[Citation] = Field(max_length=4)
    market: Market | None
    monitoring: None
    order_authorized: Literal[False]


@router.get("/monitoring")
def monitoring(_user=Depends(authorize)):
    # Only a fixed, sanitized snapshot; never read journal or notification state.
    try:
        fd = os.open("/var/lib/quantgrid/ai-dashboard-status.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o037:
                raise ValueError("unsafe status permissions")
            raw = stream.read(4097)
        if len(raw)>4096:
            raise ValueError("oversized status")
        data = json.loads(raw)
        stamp = datetime.fromisoformat(data["timestamp_utc"])
        age = (datetime.now(timezone.utc)-stamp).total_seconds()
        if not 0 <= age <= 180 or type(data["healthy"]) is not bool:
            raise ValueError("stale status")
        return {"status":"healthy" if data["healthy"] else "degraded", "as_of":stamp.isoformat()}
    except (OSError, ValueError, TypeError, KeyError):
        return {"status":"unknown", "as_of":None}


@router.post("/chat")
def chat(payload: Question, _user=Depends(authorize)):
    if not payload.question.strip():
        raise HTTPException(422, "Question required")
    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "Research busy")
    try:
        script = Path(__file__).resolve().parents[4] / "ai-agent-service" / "research_cli.py"
        with inference_lease():
            result = subprocess.run(
            ["/root/venv/bin/python", str(script)],
            input=payload.model_dump_json(), text=True, capture_output=True,
            timeout=65, check=False,
            env={k: os.environ[k] for k in ("QUANTGRID_AI_READ_DATABASE_URL", "QUANTGRID_AI_VECTOR_READ_DATABASE_URL", "QUANTGRID_OLLAMA_MODEL") if k in os.environ},
        )
        if result.returncode or len(result.stdout) > 65536:
            raise ValueError("invalid research response")
        data = json.loads(result.stdout)
        if data.get("order_authorized") is not False or not isinstance(data.get("answer"), str):
            raise ValueError("invalid research response")
        return ResearchResponse.model_validate(data).model_dump()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503,"Local research unavailable") from None
    finally:
        _slot.release()
