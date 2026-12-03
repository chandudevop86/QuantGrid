"""Opt-in admin-only research API; no execution or broker imports."""
import os
import json
import time
from threading import Lock, BoundedSemaphore
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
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


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@router.post("/chat")
def chat(payload: Question, _user=Depends(authorize)):
    if not payload.question.strip():
        raise HTTPException(422, "Question required")
    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "Research busy")
    try:
        request = Request("http://127.0.0.1:11434/api/generate",
            data=json.dumps({"model":"llama3","stream":False,"format":"json",
                "system":"Research only. Never recommend or execute trades. No market data or documents are supplied. Do not invent prices or citations. Return JSON with answer string.",
                "prompt": ("Answer in Telugu: " if payload.language=="te" else "Answer in English: ") + payload.question,
                "options":{"num_predict":512}}).encode(),
            headers={"Content-Type":"application/json"})
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=20) as response:
            raw = response.read(65537)
        if len(raw)>65536:
            raise ValueError("oversized response")
        outer = json.loads(raw)
        answer = json.loads(outer["response"])["answer"]
        if outer.get("done") is not True or not isinstance(answer,str) or not answer.strip() or len(answer)>8000:
            raise ValueError("invalid response")
        return {"answer":answer,"sources":[],"market":None,"monitoring":None,
                "order_authorized":False,"limitations":["No market or knowledge evidence connected"]}
    except Exception:
        raise HTTPException(503,"Local research unavailable") from None
    finally:
        _slot.release()
