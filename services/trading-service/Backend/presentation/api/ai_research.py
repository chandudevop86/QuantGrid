"""Opt-in admin-only research API; no execution or broker imports."""
import os
import json
import time
from threading import Lock, BoundedSemaphore
import subprocess
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal
from Backend.presentation.api.auth import current_user

router = APIRouter(prefix="/ai/research", tags=["AI research"])
_lock = Lock()
_slot = BoundedSemaphore(1)
_attempts = {}


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    language: Literal["en", "te"] = "en"


def authorize(user=Depends(current_user)):
    if user.role != "admin":
        raise HTTPException(403, "Research access restricted")
    if os.getenv("QUANTGRID_AI_RESEARCH_ENABLED") != "true":
        raise HTTPException(503, "Research disabled")
    with _lock:
        now = time.monotonic()
        for key in list(_attempts):
            if now - _attempts[key][-1] >= 60:
                del _attempts[key]
        attempts = [t for t in _attempts.get(user.id, []) if now-t < 60]
        if len(attempts) >= 5 or (user.id not in _attempts and len(_attempts) >= 1024):
            raise HTTPException(429, "Research rate limit exceeded")
        _attempts[user.id] = attempts + [now]
    return user


@router.post("/chat")
def chat(payload: Question, _user=Depends(authorize)):
    if not payload.question.strip():
        raise HTTPException(422, "Question required")
    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "Research busy")
    try:
        script = Path(__file__).resolve().parents[4] / "ai-agent-service" / "research_cli.py"
        result = subprocess.run(
            ["/root/venv/bin/python", str(script)],
            input=payload.model_dump_json(), text=True, capture_output=True,
            timeout=35, check=False,
            env={k: os.environ[k] for k in ("QUANTGRID_AI_READ_DATABASE_URL", "QUANTGRID_OLLAMA_MODEL") if k in os.environ},
        )
        if result.returncode or len(result.stdout) > 65536:
            raise ValueError("invalid research response")
        data = json.loads(result.stdout)
        if data.get("order_authorized") is not False or not isinstance(data.get("answer"), str):
            raise ValueError("invalid research response")
        return data
    except Exception:
        raise HTTPException(503,"Local research unavailable") from None
    finally:
        _slot.release()
