from types import SimpleNamespace
from unittest.mock import patch
import pytest
from fastapi import HTTPException
from Backend.presentation.api import ai_research as api
from Backend.presentation.api.ai_inference_lease import redis_lease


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
        with redis_lease():
            with pytest.raises(HTTPException) as error:
                with redis_lease():
                    pytest.fail("duplicate inference")
            assert error.value.status_code == 429
            client.eval.assert_not_called()
        client.eval.assert_called_once()
        assert client.set.call_args_list[0].kwargs == {"nx": True, "ex": 120}


def test_distributed_lease_unavailable(monkeypatch):
    monkeypatch.setenv("QUANTGRID_AI_RATE_REDIS_URL", "redis://localhost:6379/15")
    with patch("redis.Redis.from_url", side_effect=OSError("private")):
        with pytest.raises(HTTPException) as error:
            with redis_lease():
                pytest.fail("inference without guard")
        assert error.value.status_code == 503


def test_distributed_lease_lost_owner(monkeypatch):
    monkeypatch.setenv("QUANTGRID_AI_RATE_REDIS_URL", "redis://localhost:6379/15")
    with patch("redis.Redis.from_url") as factory:
        client = factory.return_value
        client.set.return_value = True
        client.get.return_value = None
        with pytest.raises(HTTPException) as error:
            with redis_lease():
                pass
        assert error.value.status_code == 503
        client.eval.assert_called_once()


def test_host_guard_contention(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from Backend.presentation.api import ai_inference_lease as guards
    monkeypatch.setenv("QUANTGRID_AI_HOST_LOCK_PATH", str(tmp_path / "inference.lock"))
    with patch.object(guards, "redis_lease", return_value=nullcontext()) as redis_guard:
        with guards.inference_lease():
            with pytest.raises(HTTPException) as error:
                with guards.inference_lease():
                    pytest.fail("duplicate host inference")
            assert error.value.status_code == 429
            redis_guard.assert_called_once()
        with guards.inference_lease():
            pass
        assert redis_guard.call_count == 2


def test_host_guard_missing_directory(monkeypatch, tmp_path):
    from Backend.presentation.api import ai_inference_lease as guards
    monkeypatch.setenv("QUANTGRID_AI_HOST_LOCK_PATH", str(tmp_path / "missing" / "inference.lock"))
    with patch.object(guards, "redis_lease") as redis_guard:
        with pytest.raises(HTTPException) as error:
            with guards.inference_lease():
                pytest.fail("missing host guard")
        assert error.value.status_code == 503
        redis_guard.assert_not_called()
