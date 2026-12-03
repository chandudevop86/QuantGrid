from types import SimpleNamespace
from unittest.mock import patch
import pytest
from fastapi import HTTPException
from Backend.presentation.api import ai_research as api


def test_access_and_rate(monkeypatch):
    admin = SimpleNamespace(id=1, role="admin")
    monkeypatch.delenv("QUANTGRID_AI_RESEARCH_ENABLED", raising=False)
    with pytest.raises(HTTPException) as error:
        api.authorize(admin)
    assert error.value.status_code == 503
    monkeypatch.setenv("QUANTGRID_AI_RESEARCH_ENABLED", "true")
    with pytest.raises(HTTPException) as error:
        api.authorize(SimpleNamespace(id=2, role="viewer"))
    assert error.value.status_code == 403
    monkeypatch.setenv("QUANTGRID_AI_RATE_REDIS_URL", "redis://localhost:6379/15")
    with patch("redis.Redis.from_url") as factory:
        client = factory.return_value.__enter__.return_value
        client.eval.side_effect = [1,2,3,4,5,6]
        for _ in range(5):
            api.authorize(admin)
        with pytest.raises(HTTPException) as error:
            api.authorize(admin)
        assert error.value.status_code == 429
        client.eval.side_effect = OSError("unavailable")
        with pytest.raises(HTTPException) as error:
            api.authorize(admin)
        assert error.value.status_code == 503


def test_subprocess_failure():
    from contextlib import nullcontext
    with patch.object(api, "inference_lease", return_value=nullcontext()), patch.object(api.subprocess, "run", side_effect=RuntimeError("private")):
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
    from contextlib import nullcontext
    with patch.object(api, "inference_lease", return_value=nullcontext()), patch.object(api.subprocess, "run", return_value=SimpleNamespace(
        returncode=0, stdout=json.dumps({"answer":"ok","order_authorized":False,"unexpected":"private"}))):
        with pytest.raises(HTTPException) as error:
            api.chat(api.Question(question="market"), None)
        assert error.value.status_code == 503


def test_distributed_lease_busy_and_release(monkeypatch):
    monkeypatch.setenv("QUANTGRID_AI_RATE_REDIS_URL", "redis://localhost:6379/15")
    with patch("redis.Redis.from_url") as factory:
        client = factory.return_value
        client.set.side_effect = [True, None]
        client.get.side_effect = lambda key: client.set.call_args_list[0].args[1].encode()
        with api.inference_lease():
            with pytest.raises(HTTPException) as error:
                with api.inference_lease():
                    pytest.fail("duplicate inference")
            assert error.value.status_code == 429
            client.eval.assert_not_called()
        client.eval.assert_called_once()
        assert client.set.call_args_list[0].kwargs == {"nx": True, "ex": 120}


def test_distributed_lease_unavailable(monkeypatch):
    monkeypatch.setenv("QUANTGRID_AI_RATE_REDIS_URL", "redis://localhost:6379/15")
    with patch("redis.Redis.from_url", side_effect=OSError("private")):
        with pytest.raises(HTTPException) as error:
            with api.inference_lease():
                pytest.fail("inference without guard")
        assert error.value.status_code == 503


def test_distributed_lease_lost_owner(monkeypatch):
    monkeypatch.setenv("QUANTGRID_AI_RATE_REDIS_URL", "redis://localhost:6379/15")
    with patch("redis.Redis.from_url") as factory:
        client = factory.return_value
        client.set.return_value = True
        client.get.return_value = None
        with pytest.raises(HTTPException) as error:
            with api.inference_lease():
                pass
        assert error.value.status_code == 503
        client.eval.assert_called_once()
