from fastapi import FastAPI
from fastapi.testclient import TestClient

from Backend.presentation.api import ai_organization_api as api


def _client(monkeypatch, tmp_path, role="admin"):
    from Backend.presentation.api.auth import current_user
    from Backend.domain.security.models import User

    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.require_roles(*api._ALLOWED_ROLES)] = lambda: role
    monkeypatch.setenv("QUANTGRID_AGENT_LEDGER_PATH", str(tmp_path / "ledger.sqlite3"))
    return TestClient(app)


def test_status_reports_real_empty_ledger(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)
    response = client.get("/api/ai-organization/status")
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "local_sqlite_agent_ledger"
    assert body["task_counts"]["planned"] == 0
    assert "execution health is not inferred" in body["note"]


def test_tasks_and_events_are_read_only_views(monkeypatch, tmp_path):
    from automation.agent_ledger import AgentLedger

    client = _client(monkeypatch, tmp_path)
    ledger = AgentLedger(tmp_path / "ledger.sqlite3")
    ledger.create_task(task_id="QG-202", project="quantgrid", title="Dashboard API", owner="owner")
    tasks = client.get("/api/ai-organization/tasks")
    assert tasks.status_code == 200
    assert tasks.json()["items"][0]["task_id"] == "QG-202"
    events = client.get("/api/ai-organization/tasks/QG-202/events")
    assert events.status_code == 200
    assert len(events.json()["events"]) == 1


def test_missing_task_returns_404(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)
    response = client.get("/api/ai-organization/tasks/missing/events")
    assert response.status_code == 404


def test_invalid_pagination_is_rejected(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)
    assert client.get("/api/ai-organization/tasks?limit=201").status_code == 422
