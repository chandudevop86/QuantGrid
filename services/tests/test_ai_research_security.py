from types import SimpleNamespace
from unittest.mock import patch
import pytest
from fastapi import HTTPException
from Backend.presentation.api import ai_research as api


def test_access_and_rate(monkeypatch):
    api._attempts.clear()
    admin = SimpleNamespace(id=1, role="admin")
    monkeypatch.delenv("QUANTGRID_AI_RESEARCH_ENABLED", raising=False)
    with pytest.raises(HTTPException) as error:
        api.authorize(admin)
    assert error.value.status_code == 503
    monkeypatch.setenv("QUANTGRID_AI_RESEARCH_ENABLED", "true")
    with pytest.raises(HTTPException) as error:
        api.authorize(SimpleNamespace(id=2, role="viewer"))
    assert error.value.status_code == 403
    for _ in range(5):
        api.authorize(admin)
    with pytest.raises(HTTPException) as error:
        api.authorize(admin)
    assert error.value.status_code == 429
    api._attempts.clear()


def test_subprocess_failure():
    with patch.object(api.subprocess, "run", side_effect=RuntimeError("private")):
        with pytest.raises(HTTPException) as error:
            api.chat(api.Question(question="market"), None)
        assert error.value.status_code == 503
        assert error.value.detail == "Local research unavailable"


def test_http_authentication(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(api.router)
    monkeypatch.setenv("QUANTGRID_AI_RESEARCH_ENABLED", "true")
    client = TestClient(app)
    assert client.post("/ai/research/chat", json={"question":"NIFTY"}).status_code == 401
    assert client.get("/ai/research/monitoring").status_code == 401
    app.dependency_overrides[api.current_user] = lambda: SimpleNamespace(id=9, role="viewer")
    assert client.post("/ai/research/chat", json={"question":"NIFTY"}).status_code == 403


def test_invalid_subprocess_response():
    import json
    with patch.object(api.subprocess, "run", return_value=SimpleNamespace(
        returncode=0, stdout=json.dumps({"answer":"ok","order_authorized":False,"unexpected":"private"}))):
        with pytest.raises(HTTPException) as error:
            api.chat(api.Question(question="market"), None)
        assert error.value.status_code == 503
