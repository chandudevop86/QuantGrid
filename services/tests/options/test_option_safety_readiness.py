from unittest.mock import MagicMock
from Backend.presentation.api import broker_api
from Backend.application.options import master_readiness
from Backend.infrastructure.broker import dhan_status


def test_missing_account_never_reports_available_capital(monkeypatch):
    monkeypatch.setattr(master_readiness, "readiness", lambda: {"ok": False})
    monkeypatch.setattr(dhan_status, "dhan_credentials", lambda: {"client_id": None})
    result = broker_api.option_safety_readiness("admin")
    assert result["live_enabled"] is False
    assert result["cap"] == 5000
    assert result["remaining"] is None
    assert result["states"] is None


def test_database_outage_never_reports_available_capital(monkeypatch):
    monkeypatch.setattr(master_readiness, "readiness", lambda: {"ok": True})
    monkeypatch.setattr(dhan_status, "dhan_credentials", lambda: {"client_id": "test"})
    session = MagicMock(side_effect=RuntimeError("offline"))
    monkeypatch.setattr(broker_api, "SessionLocal", session)
    result = broker_api.option_safety_readiness("ops")
    assert result["live_enabled"] is False
    assert result["reserved"] is None
    assert result["remaining"] is None
    assert result["states"] is None


def test_reservation_capacity_includes_unknown_exposure(monkeypatch):
    monkeypatch.setattr(master_readiness, "readiness", lambda: {"ok": True})
    monkeypatch.setattr(dhan_status, "dhan_credentials", lambda: {"client_id": "test"})
    session = MagicMock()
    db = session.return_value.__enter__.return_value
    db.get_bind.return_value.dialect.name = "postgresql"
    db.execute.return_value.all.return_value = [
        ("unknown", 1, 2000), ("reserved", 1, 1000), ("released", 1, 500),
    ]
    monkeypatch.setattr(broker_api, "SessionLocal", session)
    result = broker_api.option_safety_readiness("admin")
    assert result["reserved"] == 3000
    assert result["remaining"] == 2000
    assert result["states"]["unknown"] == 1
    assert result["live_enabled"] is False


def test_option_readiness_route_role_authorization(monkeypatch):
    from types import SimpleNamespace
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
    from Backend.presentation.api.auth import current_user

    app = FastAPI()
    app.include_router(broker_api.router, prefix="/broker")
    monkeypatch.setattr(master_readiness, "readiness", lambda: {"ok": False})
    monkeypatch.setattr(dhan_status, "dhan_credentials", lambda: {"client_id": None})
    with TestClient(app) as client:
        for role in ("admin", "ops", "trader", "developer", "viewer"):
            app.dependency_overrides[current_user] = lambda: SimpleNamespace(role=role)
            response = client.get("/broker/readiness/options")
            if role in ("admin", "ops"):
                assert response.status_code == 200
                assert response.json()["live_enabled"] is False
                assert response.json()["remaining"] is None
            else:
                assert response.status_code == 403
                assert "cap" not in response.json()

        def unauthenticated():
            raise HTTPException(status_code=401, detail="Authentication required")

        app.dependency_overrides[current_user] = unauthenticated
        response = client.get("/broker/readiness/options")
        assert response.status_code == 401
        assert "cap" not in response.json()
