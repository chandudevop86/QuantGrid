from __future__ import annotations

import json
import base64
import asyncio
import os
from io import BytesIO
from urllib.error import HTTPError

from fastapi import HTTPException

from Backend.infrastructure.broker import dhan_status
from Backend.presentation.api.broker_api import broker_status


class _FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return json.dumps({"dhanClientId": "1234567890", "clientName": "Paper User"}).encode("utf-8")


def test_dhan_status_is_paper_mode_without_token(monkeypatch):
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "1234567890")
    monkeypatch.delenv("QUANTGRID_BROKER_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("DHAN_ACCESS_TOKEN", raising=False)

    status = dhan_status.check_dhan_profile()

    assert status["provider"] == "dhan"
    assert status["configured"] is False
    assert status["connected"] is False
    assert status["paper_mode"] is True
    assert status["paper_only"] is True
    assert status["error"] == "token_missing"


def test_dhan_status_reports_missing_client_id(monkeypatch):
    monkeypatch.delenv("QUANTGRID_BROKER_CLIENT_ID", raising=False)
    monkeypatch.delenv("DHAN_CLIENT_ID", raising=False)
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token-123456789")

    status = dhan_status.check_dhan_profile()

    assert status["connected"] is False
    assert status["authenticated"] is False
    assert status["error"] == "missing_client_id"


def test_dhan_status_reports_expired_token(monkeypatch):
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(json.dumps({"exp": 1}).encode()).rstrip(b"=").decode()
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "1234567890")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", f"{header}.{payload}.sig")

    status = dhan_status.check_dhan_profile()

    assert status["connected"] is False
    assert status["error"] == "token_expired"


def test_dhan_status_reports_invalid_token(monkeypatch):
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "1234567890")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token-123456789")

    def fake_urlopen(*_args, **_kwargs):
        raise HTTPError("https://api.dhan.co/v2/profile", 401, "unauthorized", {}, BytesIO(b"{}"))

    monkeypatch.setattr(dhan_status, "urlopen", fake_urlopen)

    status = dhan_status.check_dhan_profile()

    assert status["connected"] is False
    assert status["authenticated"] is False
    assert status["error"] == "invalid_token"


def test_dhan_status_validates_profile_without_enabling_real_orders(monkeypatch):
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token-123456789")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "1234567890")
    monkeypatch.setattr(dhan_status, "urlopen", lambda *_args, **_kwargs: _FakeResponse())

    status = dhan_status.check_dhan_profile()

    assert status["provider"] == "dhan"
    assert status["configured"] is True
    assert status["connected"] is True
    assert status["authenticated"] is True
    assert status["paper_mode"] is True
    assert status["paper_only"] is True
    assert status["account_name"] == "Paper User"


def test_dhan_profile_cache_reuses_health_and_invalidates_for_new_credentials(monkeypatch):
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token-one")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "1234567890")
    calls = 0

    def profile_check(credentials, *, timeout):
        nonlocal calls
        calls += 1
        return {"provider": "dhan", "connected": True, "timeout": timeout}

    monkeypatch.setattr(dhan_status, "_check_dhan_profile", profile_check)

    first = dhan_status.cached_dhan_profile(timeout=1.5)
    second = dhan_status.cached_dhan_profile(timeout=1.5)
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token-two")
    third = dhan_status.cached_dhan_profile(timeout=1.5)

    assert first == second
    assert third["connected"] is True
    assert calls == 2


def test_broker_status_keeps_real_money_orders_disabled(monkeypatch):
    monkeypatch.setenv("QUANTGRID_BROKER_PROVIDER", "dhan")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token-123456789")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "1234567890")
    monkeypatch.setenv("QUANTGRID_ENABLE_LIVE_TRADING", "false")
    monkeypatch.setattr(dhan_status, "urlopen", lambda *_args, **_kwargs: _FakeResponse())

    status = broker_status()

    assert status["provider"] == "dhan"
    assert status["connected"] is True
    assert status["paper_mode"] is True
    assert status["live_trading_enabled"] is False
    assert status["real_money_orders_enabled"] is False


def test_broker_status_uses_shared_profile_cache(monkeypatch):
    from Backend.presentation.api import broker_api

    monkeypatch.setenv("QUANTGRID_BROKER_PROVIDER", "dhan")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token-123456789")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "1234567890")
    monkeypatch.setattr(
        broker_api,
        "cached_dhan_profile",
        lambda: {"provider": "dhan", "configured": True, "connected": True},
    )
    monkeypatch.setattr(
        broker_api,
        "check_dhan_profile",
        lambda: (_ for _ in ()).throw(AssertionError("status route bypassed shared cache")),
    )

    assert broker_api.broker_status()["connected"] is True


def test_dhan_option_chain_status_reports_data_api_failure(monkeypatch):
    from Backend.presentation.api import broker_api, market_api

    monkeypatch.setenv("QUANTGRID_BROKER_PROVIDER", "dhan")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token-123456789")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "1234567890")
    monkeypatch.setattr(broker_api, "check_dhan_profile", lambda: {"connected": True, "error": None})
    monkeypatch.setattr(market_api, "_dhan_underlying", lambda symbol: (13, "IDX_I"))
    monkeypatch.setattr(
        market_api,
        "_dhan_option_provider_payload",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("Dhan option-chain API rejected the request without an error message.")),
    )

    status = broker_api._dhan_option_chain_readiness("NIFTY")

    assert status["profile_connected"] is True
    assert status["option_chain_access"] is False
    assert status["data_api_connected"] is False
    assert "Data APIs" in status["suggested_actions"][0]
    assert "without an error message" in status["message"]



def test_dhan_option_chain_preflight_808_requires_credentials_not_subscription(monkeypatch):
    from Backend.presentation.api import broker_api, market_api

    monkeypatch.setattr(
        broker_api, "check_dhan_profile", lambda: {"connected": True, "error": None}
    )
    monkeypatch.setattr(market_api, "_dhan_underlying", lambda symbol: (13, "IDX_I"))
    monkeypatch.setattr(
        market_api,
        "_dhan_option_provider_payload",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError(
            "Dhan Option Chain request rejected (HTTP 401). "
            "Dhan reports an invalid client ID or access token (808). "
            "Provider response: (808): Authentication Failed"
        )),
    )

    status = broker_api._dhan_option_chain_readiness("NIFTY")

    assert status["profile_connected"] is True
    assert status["data_api_connected"] is False
    assert status["option_chain_access"] is False
    assert status["diagnostics_code"] == "dhan_invalid_client_or_token"
    assert any("token" in x.lower() for x in status["suggested_actions"])
    assert not any("whitelist" in x.lower() for x in status["suggested_actions"])

def test_dhan_option_chain_status_reports_expiry_success(monkeypatch):
    from Backend.presentation.api import broker_api, market_api

    monkeypatch.setattr(broker_api, "check_dhan_profile", lambda: {"connected": True, "error": None})
    monkeypatch.setattr(market_api, "_dhan_underlying", lambda symbol: (13, "IDX_I"))
    monkeypatch.setattr(
        market_api,
        "_dhan_option_provider_payload",
        lambda path, body: {"status": "success", "data": {"data": ["2026-07-30"]}},
    )

    status = broker_api._dhan_option_chain_readiness("NIFTY")

    assert status["profile_connected"] is True
    assert status["option_chain_access"] is True
    assert status["data_api_connected"] is True
    assert status["expiry_available"] is True
    assert status["expiry"] == "2026-07-30"

def test_trader_cannot_change_global_dhan_credentials(app_client, monkeypatch):
    from Backend.presentation.api import broker_api
    from conftest import make_admin_headers

    monkeypatch.setattr(broker_api, "check_dhan_profile", lambda: {"provider": "dhan", "connected": True, "error": None})
    monkeypatch.setenv("QUANTGRID_BROKER_PROVIDER", "existing-provider")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "existing-client")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "existing-token")

    create = app_client.post(
        "/admin/users/create",
        json={"username": "trader-persist", "password": "TraderPass1!", "role": "trader"},
        headers=make_admin_headers(app_client),
    )
    assert create.status_code == 200
    login = app_client.post("/auth/login", json={"username": "trader-persist", "password": "TraderPass1!"})
    assert login.status_code == 200
    trader_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    denied = app_client.post(
        "/broker/dhan/login",
        json={"client_id": "1234567890", "access_token": "token-123456789", "persist": True},
        headers=trader_headers,
    )
    assert denied.status_code == 403
    assert os.environ["QUANTGRID_BROKER_PROVIDER"] == "existing-provider"
    assert os.environ["QUANTGRID_BROKER_CLIENT_ID"] == "existing-client"
    assert os.environ["QUANTGRID_BROKER_ACCESS_TOKEN"] == "existing-token"

    denied_transient = app_client.post(
        "/broker/dhan/login",
        json={"client_id": "1234567890", "access_token": "token-123456789", "persist": False},
        headers=trader_headers,
    )
    assert denied_transient.status_code == 403
    assert os.environ["QUANTGRID_BROKER_PROVIDER"] == "existing-provider"
    assert os.environ["QUANTGRID_BROKER_CLIENT_ID"] == "existing-client"
    assert os.environ["QUANTGRID_BROKER_ACCESS_TOKEN"] == "existing-token"


def test_broker_upstream_errors_do_not_expose_credentials(monkeypatch):
    from Backend.presentation.api import broker_api

    secret = "https://token:password@broker.internal/orders"

    class FailingBroker:
        async def cancel_order(self, _order_id):
            raise RuntimeError(secret)

    monkeypatch.setattr(broker_api, "broker_client_for_mode", lambda _mode: FailingBroker())

    async def scenario():
        try:
            await broker_api.cancel_order("order-1", _role="admin", execution_mode="live")
        except HTTPException as exc:
            assert exc.status_code == 502
            assert exc.detail["code"] == "broker_upstream_unavailable"
            assert exc.detail["operation"] == "cancel_order"
            assert secret not in str(exc.detail)
        else:
            raise AssertionError("broker failure should return a sanitized HTTP error")

    asyncio.run(scenario())



def test_dhan_profile_transport_errors_are_sanitized(monkeypatch):
    from urllib.error import URLError

    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "1234567890")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "test-token")
    secret = "sensitive-upstream-detail"
    for error, expected in (
        (TimeoutError(secret), "api_timeout"),
        (URLError(TimeoutError(secret)), "api_timeout"),
        (URLError(ConnectionRefusedError(secret)), "api_unavailable"),
        (HTTPError("https://api.dhan.co/v2/profile", 503, secret, {}, None), "http_503"),
    ):
        def fail(*args, **kwargs):
            raise error
        monkeypatch.setattr(dhan_status, "urlopen", fail)
        status = dhan_status.check_dhan_profile()
        assert status["error"] == expected
        assert status["connected"] is False
        assert status["authenticated"] is False
        assert status["paper_only"] is True
        assert secret not in str(status)
        if expected == "http_503":
            assert "token" not in status["message"].lower()


def test_profile_cache_uses_one_credential_snapshot(monkeypatch):
    from unittest.mock import Mock
    old = {"client_id": "1234567890", "access_token": "old-test-token"}
    new = {"client_id": "1234567890", "access_token": "new-test-token"}
    resolver = Mock(side_effect=[old, new])
    monkeypatch.setattr(dhan_status, "dhan_credentials", resolver)
    monkeypatch.setattr(dhan_status, "_PROFILE_CACHE",
                        {"key": None, "expires_at": 0.0, "status": None})
    observed = []

    def request(req, **kwargs):
        observed.append(req.get_header("Access-token"))
        if observed[-1] == old["access_token"]:
            raise HTTPError("https://api.dhan.co/v2/profile", 401,
                            "unauthorized", {}, BytesIO(b"{}"))
        return _FakeResponse()

    monkeypatch.setattr(dhan_status, "urlopen", request)
    assert dhan_status.cached_dhan_profile()["authenticated"] is False
    assert dhan_status.cached_dhan_profile()["authenticated"] is True
    assert observed == [old["access_token"], new["access_token"]]
    assert resolver.call_count == 2


def test_dhan_login_rejected_candidate_preserves_credentials(tmp_path, monkeypatch):
    import pytest
    from Backend.presentation.api import broker_api

    path = tmp_path / ".env"
    original = "QUANTGRID_BROKER_ACCESS_TOKEN=existing-token\n"
    path.write_text(original, encoding="utf-8")
    monkeypatch.setattr(broker_api, "_env_file_path", lambda: path)
    monkeypatch.setenv("QUANTGRID_BROKER_PROVIDER", "dhan")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "existing-client")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "existing-token")

    def reject(credentials):
        assert credentials == {"client_id": "candidate-client", "access_token": "candidate-token"}
        assert os.environ["QUANTGRID_BROKER_ACCESS_TOKEN"] == "existing-token"
        return {"connected": False, "authenticated": False, "error": "invalid_token"}

    monkeypatch.setattr(broker_api, "validate_dhan_credentials", reject)
    for persist in (True, False):
        with pytest.raises(HTTPException) as error:
            broker_api.dhan_login(broker_api.DhanLoginRequest(
                client_id="candidate-client", access_token="candidate-token", persist=persist
            ), _role="admin")
        assert error.value.status_code == 400
        assert os.environ["QUANTGRID_BROKER_CLIENT_ID"] == "existing-client"
        assert os.environ["QUANTGRID_BROKER_ACCESS_TOKEN"] == "existing-token"
        assert path.read_text(encoding="utf-8") == original


def test_dhan_candidate_validation_does_not_publish(monkeypatch):
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "existing-client")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "existing-token")
    monkeypatch.setattr(dhan_status, "urlopen", lambda *args, **kwargs: _FakeResponse())
    result = dhan_status.validate_dhan_credentials(
        {"client_id": "1234567890", "access_token": "candidate-token"}
    )
    assert result["authenticated"] is True
    assert os.environ["QUANTGRID_BROKER_CLIENT_ID"] == "existing-client"
    assert os.environ["QUANTGRID_BROKER_ACCESS_TOKEN"] == "existing-token"


def test_dhan_profile_rejects_token_expiring_during_request(monkeypatch):
    clock = [100]
    payload = base64.urlsafe_b64encode(json.dumps({"exp": 101}).encode()).rstrip(b"=").decode()
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "1234567890")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", f"header.{payload}.sig")
    monkeypatch.setattr(dhan_status.time, "time", lambda: clock[0])
    monkeypatch.setattr(dhan_status, "_PROFILE_CACHE",
                        {"key": None, "expires_at": 0.0, "status": None})

    def response(*args, **kwargs):
        clock[0] = 101
        return _FakeResponse()

    monkeypatch.setattr(dhan_status, "urlopen", response)
    status = dhan_status.cached_dhan_profile()
    assert status["authenticated"] is False
    assert status["connected"] is False
    assert status["error"] == "token_expired"
    assert status["paper_only"] is True


def test_dhan_env_atomic_write_failure_preserves_original(tmp_path, monkeypatch):
    import pytest
    from Backend.presentation.api import broker_api

    path = tmp_path / ".env"
    path.write_text("EXISTING=value\n", encoding="utf-8")

    def fail_replace(*args):
        raise OSError("simulated replacement failure")

    monkeypatch.setattr(broker_api.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated replacement failure"):
        broker_api._write_env_values(path, {"NEW_KEY": "new-value"})
    assert path.read_text(encoding="utf-8") == "EXISTING=value\n"
    assert set(p.name for p in tmp_path.iterdir()) == {".env", ".env.lock"}


def test_dhan_env_concurrent_updates_preserve_values_and_permissions(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from stat import S_IMODE
    from Backend.presentation.api import broker_api

    path = tmp_path / ".env"
    path.write_text("# existing\nEXISTING=value\n", encoding="utf-8")
    path.chmod(0o644)
    barrier = Barrier(8)

    def update(index):
        barrier.wait(timeout=15)
        broker_api._write_env_values(path, {f"KEY_{index}": str(index)})

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(update, range(8)))
    lines = path.read_text(encoding="utf-8").splitlines()
    assert "# existing" in lines
    assert "EXISTING=value" in lines
    assert all(f"KEY_{i}={i}" in lines for i in range(8))
    assert S_IMODE(path.stat().st_mode) == 0o600
    assert S_IMODE((tmp_path / ".env.lock").stat().st_mode) == 0o600


def test_dhan_login_rejects_configuration_line_injection(monkeypatch):
    import pytest
    from Backend.presentation.api import broker_api

    def unexpected(*args, **kwargs):
        pytest.fail("Invalid candidate must not reach validation or persistence")

    monkeypatch.setattr(broker_api, "validate_dhan_credentials", unexpected)
    monkeypatch.setattr(broker_api, "_write_env_values", unexpected)
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "existing-token")
    for value in ("candidate\nOTHER_SETTING=true", "candidate\rOTHER_SETTING=true", "candidate\x00suffix", "   "):
        with pytest.raises(HTTPException) as error:
            broker_api.dhan_login(broker_api.DhanLoginRequest(
                client_id="candidate-client", access_token=value, persist=True
            ), _role="admin")
        assert error.value.status_code == 400
        assert os.environ["QUANTGRID_BROKER_ACCESS_TOKEN"] == "existing-token"


def test_dhan_login_publication_lock(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from Backend.presentation.api import broker_api

    path = tmp_path / ".env"
    monkeypatch.setattr(broker_api, "_env_file_path", lambda: path)
    monkeypatch.setenv("QUANTGRID_BROKER_PROVIDER", "dhan")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "initial-client")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "initial-token")
    persisted, release, validated = Event(), Event(), Event()
    original_write = broker_api._write_env_values

    def validate(credentials):
        if credentials["client_id"] == "second-client":
            validated.set()
        return {"connected": True, "authenticated": True}

    def write(target, values):
        original_write(target, values)
        if values["QUANTGRID_BROKER_CLIENT_ID"] == "first-client":
            persisted.set()
            assert release.wait(10)

    monkeypatch.setattr(broker_api, "validate_dhan_credentials", validate)
    monkeypatch.setattr(broker_api, "_write_env_values", write)

    def login(prefix):
        return broker_api.dhan_login(broker_api.DhanLoginRequest(
            client_id=prefix + "-client", access_token=prefix + "-token", persist=True
        ), _role="admin")

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(login, "first")
        try:
            assert persisted.wait(10)
            second = pool.submit(login, "second")
            assert validated.wait(10)
            acquired = broker_api.DHAN_CREDENTIAL_LOCK.acquire(blocking=False)
            if acquired:
                broker_api.DHAN_CREDENTIAL_LOCK.release()
            assert not acquired
        finally:
            release.set()
        first.result(timeout=10)
        second.result(timeout=10)
    assert dhan_status.dhan_credentials() == {
        "client_id": "second-client", "access_token": "second-token",
    }
    assert "QUANTGRID_BROKER_CLIENT_ID=second-client" in path.read_text()
    assert "QUANTGRID_BROKER_ACCESS_TOKEN=second-token" in path.read_text()


def test_settings_access_waits_for_credential_publication(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from Backend.core import config
    from Backend.core.credential_lock import DHAN_CREDENTIAL_LOCK

    entered = Event()
    release = Event()
    attempted = Event()
    read = Event()
    sentinel = object()

    def cached():
        read.set()
        return sentinel

    monkeypatch.setattr(config, "_cached_settings", cached)

    def writer():
        with DHAN_CREDENTIAL_LOCK:
            entered.set()
            assert release.wait(10)

    def reader():
        attempted.set()
        return config.get_settings()

    with ThreadPoolExecutor(max_workers=2) as pool:
        writing = pool.submit(writer)
        try:
            assert entered.wait(10)
            reading = pool.submit(reader)
            assert attempted.wait(10)
            assert not read.wait(0.1)
        finally:
            release.set()
        writing.result(timeout=10)
        assert reading.result(timeout=10) is sentinel
    assert read.is_set()


def test_dhan_provider_health_waits_for_credential_publication(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from Backend.core.credential_lock import DHAN_CREDENTIAL_LOCK
    from Backend.infrastructure.market_data.dhan_provider import DhanProvider

    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "test-client")
    monkeypatch.delenv("QUANTGRID_BROKER_ACCESS_TOKEN", raising=False)
    entered, attempted, release, finished = Event(), Event(), Event(), Event()

    def writer():
        with DHAN_CREDENTIAL_LOCK:
            entered.set()
            assert release.wait(10)
            monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "test-token")

    def reader():
        attempted.set()
        result = DhanProvider().health_check()
        finished.set()
        return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        writing = pool.submit(writer)
        try:
            assert entered.wait(10)
            reading = pool.submit(reader)
            assert attempted.wait(10)
            assert not finished.wait(0.1)
        finally:
            release.set()
        writing.result(timeout=10)
        result = reading.result(timeout=10)
    assert result["configured"] is True
    assert result["missing_config"] == []


def test_dhan_sdk_rejects_expired_credentials(monkeypatch):
    import base64
    import json
    import sys
    import types
    import pytest
    from Backend.infrastructure.market_data import dhan_sdk
    payload = base64.urlsafe_b64encode(json.dumps({"exp": 1}).encode()).decode().rstrip("=")
    token = "header." + payload + ".signature"
    monkeypatch.setattr(dhan_sdk, "dhan_credentials", lambda: {"client_id": "123", "access_token": token})
    def forbidden(*args, **kwargs):
        pytest.fail("expired credential reached SDK constructor")
    monkeypatch.setitem(sys.modules, "dhanhq", types.SimpleNamespace(DhanContext=forbidden, dhanhq=forbidden, MarketFeed=forbidden))
    for factory in (dhan_sdk.dhan_sdk_client, dhan_sdk.dhan_market_feed_class):
        with pytest.raises(dhan_sdk.DhanSdkUnavailable, match="token expired"):
            factory()


def test_shared_dhan_credentials_follow_atomic_rotation(tmp_path, monkeypatch):
    from Backend.infrastructure.broker import dhan_status
    from Backend.presentation.api import broker_api
    path = tmp_path / "shared.env"
    monkeypatch.setenv("QUANTGRID_DHAN_SHARED_ENV_FILE", str(path))
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "stale-process-token")
    def rotate(token):
        broker_api._write_env_values(path, {"QUANTGRID_BROKER_CLIENT_ID": "123", "QUANTGRID_BROKER_ACCESS_TOKEN": token})
    rotate("first-token")
    assert dhan_status.dhan_credentials() == {"client_id": "123", "access_token": "first-token"}
    rotate("second-token")
    assert dhan_status.dhan_credentials() == {"client_id": "123", "access_token": "second-token"}
    path.chmod(0o644)
    assert dhan_status.dhan_credentials() == {"client_id": None, "access_token": None}
    path.unlink()
    assert dhan_status.dhan_credentials() == {"client_id": None, "access_token": None}


def test_dhan_renewal_success_and_uncertain_outcome(tmp_path, monkeypatch):
    import base64
    import json
    from Backend.infrastructure.broker.dhan_renewal import renew_once
    from Backend.infrastructure.broker.dhan_status import _read_shared_credentials
    from Backend.presentation.api.broker_api import _write_env_values
    monkeypatch.setenv("QUANTGRID_DHAN_RENEWAL_ENABLED", "true")
    monkeypatch.setenv("QUANTGRID_DHAN_TOKEN_ORIGIN", "dhan_web")
    def token(exp):
        return "header." + base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=") + ".signature"
    path = tmp_path / "shared.env"
    old, new = token(2000), token(90000)
    def reset():
        _write_env_values(path, {"QUANTGRID_BROKER_CLIENT_ID": "123", "QUANTGRID_BROKER_ACCESS_TOKEN": old})
    reset()
    calls = []
    def request(credentials):
        calls.append(credentials["client_id"])
        return {"accessToken": new}
    def valid(candidate):
        return {"connected": True, "authenticated": True}
    assert renew_once(path, request=request, validate=valid, clock=lambda: 1000) == "renewed"
    assert _read_shared_credentials(str(path))["access_token"] == new
    assert renew_once(path, request=request, validate=valid, clock=lambda: 1000) == "not_due"
    reset()
    def uncertain(credentials):
        calls.append(credentials["client_id"])
        raise TimeoutError()
    assert renew_once(path, request=uncertain, validate=valid, clock=lambda: 1000) == "reconciliation_required"
    assert renew_once(path, request=request, validate=valid, clock=lambda: 1000) == "reconciliation_required"
    assert len(calls) == 2
    assert _read_shared_credentials(str(path))["access_token"] == old


def test_dhan_renewal_recovers_replacement_without_second_request(tmp_path, monkeypatch):
    import base64
    import json
    import multiprocessing
    import fcntl
    from Backend.infrastructure.broker.dhan_renewal import renew_once
    from Backend.infrastructure.broker.dhan_status import _read_shared_credentials
    from Backend.presentation.api import broker_api
    monkeypatch.setenv("QUANTGRID_DHAN_RENEWAL_ENABLED", "true")
    monkeypatch.setenv("QUANTGRID_DHAN_TOKEN_ORIGIN", "dhan_web")
    def token(exp):
        return "header." + base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=") + ".signature"
    path = tmp_path / "shared.env"
    old, new = token(2000), token(90000)
    broker_api._write_env_values(path, {"QUANTGRID_BROKER_CLIENT_ID": "123", "QUANTGRID_BROKER_ACCESS_TOKEN": old})
    calls = []
    def request(credentials):
        calls.append(1)
        return {"accessToken": new}
    def valid(candidate):
        return {"connected": True, "authenticated": True}
    def run():
        return renew_once(path, request=request, validate=valid, clock=lambda: 1000)
    ctx = multiprocessing.get_context("fork")
    ready, release = ctx.Event(), ctx.Event()
    def hold():
        with path.with_name(path.name + ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            ready.set()
            release.wait(10)
    process = ctx.Process(target=hold)
    process.start()
    try:
        assert ready.wait(5)
        assert run() == "busy"
        assert calls == []
    finally:
        release.set()
        process.join(5)
        if process.is_alive():
            process.terminate()
            process.join()
    def fail(*args):
        raise OSError("simulated publication failure")
    with monkeypatch.context() as patch:
        patch.setattr(broker_api, "_write_env_values_locked", fail)
        assert run() == "reconciliation_required"
    recovery = path.with_name(path.name + ".renewal-recovery")
    assert recovery.stat().st_mode & 0o777 == 0o600
    assert _read_shared_credentials(str(path))["access_token"] == old
    assert run() == "renewed"
    assert calls == [1]
    assert _read_shared_credentials(str(path))["access_token"] == new
    assert not recovery.exists()

    # A crash/failure clearing the fence must leave the replacement recoverable.
    broker_api._write_env_values(path, {"QUANTGRID_BROKER_CLIENT_ID": "123", "QUANTGRID_BROKER_ACCESS_TOKEN": old})
    fence = path.with_name(path.name + ".renewal-pending")
    original_unlink = type(path).unlink

    def fail_fence(self, *args, **kwargs):
        if self == fence:
            raise OSError("simulated fence cleanup failure")
        return original_unlink(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(path), "unlink", fail_fence)
        assert run() == "reconciliation_required"
    assert recovery.exists()
    assert run() == "renewed"
    assert calls == [1, 1]
    assert not recovery.exists()
    assert not fence.exists()



def test_shared_dhan_credentials_running_process_adopts_rotation(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys
    from Backend.presentation.api import broker_api

    path = tmp_path / "shared.env"
    monkeypatch.setenv("QUANTGRID_DHAN_SHARED_ENV_FILE", str(path))
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "stale-process-token")

    def rotate(client, token):
        broker_api._write_env_values(path, {
            "QUANTGRID_BROKER_CLIENT_ID": client,
            "QUANTGRID_BROKER_ACCESS_TOKEN": token,
        })

    rotate("123", "first-token")
    code = """
import sys
from Backend.infrastructure.broker.dhan_status import dhan_credentials
assert dhan_credentials() == {"client_id": "123", "access_token": "first-token"}
print("ready", flush=True)
assert sys.stdin.readline().strip() == "rotate"
assert dhan_credentials() == {"client_id": "456", "access_token": "second-token"}
print("rotated", flush=True)
assert sys.stdin.readline().strip() == "remove"
assert dhan_credentials() == {"client_id": None, "access_token": None}
"""
    import select
    with subprocess.Popen(
        [sys.executable, "-u", "-c", code], env=os.environ.copy(),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True,
    ) as child:
        try:
            assert select.select([child.stdout], [], [], 15)[0]
            assert child.stdout.readline().strip() == "ready"
            rotate("456", "second-token")
            child.stdin.write("rotate\n")
            child.stdin.flush()
            assert select.select([child.stdout], [], [], 15)[0]
            assert child.stdout.readline().strip() == "rotated"
            path.unlink()
            child.stdin.write("remove\n")
            child.stdin.flush()
            assert child.wait(timeout=15) == 0
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()


def test_shared_dhan_credentials_match_across_independent_backend_worker_processes(tmp_path, monkeypatch):
    """Both services must read the same atomic snapshot, never their own stale env."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    from Backend.presentation.api import broker_api

    path = tmp_path / "shared-credentials.env"
    monkeypatch.setenv("QUANTGRID_DHAN_SHARED_ENV_FILE", str(path))
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "stale-parent")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "stale-parent-token")
    service_root = Path(__file__).resolve().parents[1] / "trading-service"
    child_env = os.environ.copy()
    child_env["PYTHONPATH"] = os.pathsep.join([str(service_root), child_env.get("PYTHONPATH", "")])
    code = """
import sys
from Backend.infrastructure.broker.dhan_status import dhan_credentials
credentials = dhan_credentials()
assert credentials == {"client_id": "trusted-account", "access_token": sys.argv[1]}
"""
    def verify_both(expected):
        for role in ("backend", "worker"):
            process_env = dict(child_env)
            process_env["QUANTGRID_BROKER_CLIENT_ID"] = f"stale-{role}"
            process_env["QUANTGRID_BROKER_ACCESS_TOKEN"] = f"stale-{role}-token"
            subprocess.run(
                [sys.executable, "-c", code, expected],
                cwd=service_root, env=process_env, check=True, timeout=15,
            )
    for token in ("first-test-token", "rotated-test-token"):
        broker_api._write_env_values(path, {
            "QUANTGRID_BROKER_CLIENT_ID": "trusted-account",
            "QUANTGRID_BROKER_ACCESS_TOKEN": token,
        })
        verify_both(token)

    # Missing or unsafe shared state must not reuse process-local credentials.
    path.chmod(0o644)
    fail_closed_code = """
from Backend.infrastructure.broker.dhan_status import dhan_credentials
assert dhan_credentials() == {"client_id": None, "access_token": None}
"""
    subprocess.run([sys.executable, "-c", fail_closed_code],
                   cwd=service_root, env=child_env, check=True, timeout=15)
    path.unlink()
    subprocess.run([sys.executable, "-c", fail_closed_code],
                   cwd=service_root, env=child_env, check=True, timeout=15)


def test_shared_dhan_readiness_tracks_rotation_without_legacy_env(tmp_path, monkeypatch):
    import base64
    import json
    from Backend.core import config
    from Backend.infrastructure.market_data.dhan_provider import DhanProvider
    from Backend.presentation.api import broker_api

    path = tmp_path / "shared.env"
    monkeypatch.setenv("QUANTGRID_DHAN_SHARED_ENV_FILE", str(path))
    monkeypatch.setenv("QUANTGRID_BROKER_PROVIDER", "dhan")
    for key in ("QUANTGRID_BROKER_CLIENT_ID", "QUANTGRID_BROKER_ACCESS_TOKEN",
                "DHAN_CLIENT_ID", "DHAN_ACCESS_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(config, "ENV_FILE_LOADED", True)
    config._cached_settings.cache_clear()
    provider = DhanProvider()

    def publish(token):
        broker_api._write_env_values(path, {
            "QUANTGRID_BROKER_CLIENT_ID": "test-account",
            "QUANTGRID_BROKER_ACCESS_TOKEN": token,
        })

    def assert_readiness(expected):
        assert config.get_settings().broker_configured is expected
        assert provider.health_check()["configured"] is expected
        assert provider.health_check()["healthy"] is expected
        assert config.get_settings().live_trading_enabled is False

    monkeypatch.setenv("QUANTGRID_ENABLE_LIVE_TRADING", "false")
    try:
        assert_readiness(False)
        publish("first-test-token")
        assert_readiness(True)
        secret = config.get_settings().auth_secret
        publish("rotated-test-token")
        assert_readiness(True)
        assert config.get_settings().auth_secret == secret

        # A stale environment must not override a missing, unsafe or expired file.
        monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "stale-account")
        monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "stale-token")
        encoded = base64.urlsafe_b64encode(json.dumps({"exp": 1}).encode()).decode().rstrip("=")
        publish(f"header.{encoded}.signature")
        assert_readiness(False)
        publish("recovered-test-token")
        assert_readiness(True)
        path.chmod(0o644)
        assert_readiness(False)
        path.unlink()
        assert_readiness(False)
    finally:
        config._cached_settings.cache_clear()


def test_file_only_status_tracks_rotation_without_exposing_secrets(tmp_path, monkeypatch):
    from dataclasses import replace
    from Backend.presentation.api import broker_api

    path = tmp_path / "shared.env"
    monkeypatch.setenv("QUANTGRID_DHAN_SHARED_ENV_FILE", str(path))
    monkeypatch.delenv("QUANTGRID_BROKER_PROVIDER", raising=False)
    settings = replace(broker_api.get_settings(), broker_provider=None, broker_configured=False)
    monkeypatch.setattr(broker_api, "get_settings", lambda: settings)
    calls = []
    monkeypatch.setattr(dhan_status, "urlopen", lambda *a, **kw: calls.append(True) or _FakeResponse())

    def publish(token):
        broker_api._write_env_values(path, {
            "QUANTGRID_BROKER_CLIENT_ID": "1234567890",
            "QUANTGRID_BROKER_ACCESS_TOKEN": token,
        })
        result = broker_status()
        assert result["shared_credentials"] is True
        assert result["real_money_orders_enabled"] is False
        for secret in (token, "1234567890", str(path)):
            assert secret not in json.dumps(result)
        return result

    assert broker_status()["connected"] is False
    assert publish("synthetic-first")["connected"]
    expired = base64.urlsafe_b64encode(b'{"exp":1}').decode().rstrip("=")
    assert publish(f"test.{expired}.test")["error"] == "token_expired"
    assert publish("synthetic-second")["connected"]
    assert len(calls) == 2
    path.unlink()
    assert broker_status()["connected"] is False

    other = replace(settings, broker_provider="zerodha")
    monkeypatch.setenv("QUANTGRID_BROKER_PROVIDER", "zerodha")
    monkeypatch.setattr(broker_api, "get_settings", lambda: other)
    assert broker_status()["provider"] == "zerodha"


def test_dhan_market_feed_rejects_stale_reconnect(monkeypatch):
    import asyncio
    import pytest
    from dhanhq import MarketFeed
    from Backend.infrastructure.market_data import dhan_sdk

    credentials = {"client_id": "123", "access_token": "first-token"}
    monkeypatch.setattr(dhan_sdk, "dhan_credentials", lambda: dict(credentials))
    calls = []

    async def connect(feed):
        calls.append(feed.access_token)

    monkeypatch.setattr(MarketFeed, "connect", connect)
    context, factory = dhan_sdk.dhan_market_feed_class()
    feed = factory(context, [], "v2")
    try:
        feed.loop.run_until_complete(feed.connect())
        credentials["access_token"] = "second-token"
        with pytest.raises(dhan_sdk.DhanSdkUnavailable, match="credentials changed"):
            feed.loop.run_until_complete(feed.connect())
        credentials["access_token"] = None
        with pytest.raises(dhan_sdk.DhanSdkUnavailable, match="not configured"):
            feed.loop.run_until_complete(feed.connect())
        assert calls == ["first-token"]
    finally:
        feed.loop.close()
        asyncio.set_event_loop(None)


def test_dhan_sdk_receiving_and_cleanup(monkeypatch):
    import asyncio
    from dhanhq import DhanContext, MarketFeed

    events = []

    class Socket:
        async def send(self, data):
            events.append("disconnect-message")

        async def close(self):
            events.append("closed")

    async def connect(feed):
        events.append("connected")
        feed.ws = Socket()

    async def receive(feed):
        events.append("received")
        feed._running = False
        return {"tick": 1}

    monkeypatch.setattr(MarketFeed, "connect", connect)
    monkeypatch.setattr(MarketFeed, "get_instrument_data", receive)
    monkeypatch.setattr(MarketFeed, "_is_ws_closed", lambda self: False)
    feed = MarketFeed(DhanContext("123", "test-token"), [], "v2",
                      on_message=lambda _, data: events.append(data["tick"]))
    try:
        feed.run_forever()
        assert events == ["connected"]
        feed.run()
        assert events == ["connected", "connected", "received", 1]
        feed.close_connection()
        assert events[-1] == "closed"
        assert not feed._running
    finally:
        feed.loop.close()
        asyncio.set_event_loop(None)


def test_dhan_provider_tick_receiving_cleanup(monkeypatch):
    import pytest
    from Backend.infrastructure.market_data import dhan_provider

    events = []
    failure = RuntimeError("receive failed")
    state = {"receive_error": False, "cleanup_error": False}

    class Feed:
        Ticker = 15

        def __init__(self, context, instruments, version):
            events.append(("init", instruments, version))

        def run(self):
            events.append("receive")
            if state["receive_error"]:
                raise failure

        def close_connection(self):
            events.append("close")
            if state["cleanup_error"]:
                raise ValueError("cleanup failed")

    provider = dhan_provider.DhanProvider()
    monkeypatch.setattr(provider, "_require_configured", lambda: None)
    monkeypatch.setattr(provider, "resolve_instrument", lambda symbol: {
        "security_id": "13", "exchange_segment": "IDX_I"
    })
    monkeypatch.setattr(dhan_provider, "dhan_market_feed_class", lambda: (object(), Feed))

    provider.subscribe_ticks(["NIFTY"])
    assert events == [("init", [("IDX_I", "13", 15)], "v2"), "receive", "close"]

    events.clear()
    state["receive_error"] = True
    state["cleanup_error"] = True
    with pytest.raises(RuntimeError) as caught:
        provider.subscribe_ticks(["NIFTY"])
    assert caught.value is failure
    assert events[-2:] == ["receive", "close"]

    events.clear()
    state["receive_error"] = False
    with pytest.raises(ValueError, match="cleanup failed"):
        provider.subscribe_ticks(["NIFTY"])
    assert events[-2:] == ["receive", "close"]

    events.clear()
    with pytest.raises(dhan_provider.MarketDataProviderError, match="requires instruments"):
        provider.subscribe_ticks([])
    assert events == []


def test_dhan_receiving_stops_after_credential_rotation(monkeypatch):
    import asyncio
    import pytest
    from dhanhq import MarketFeed
    from Backend.infrastructure.market_data import dhan_sdk

    credentials = {
        "client_id": "123",
        "access_token": "first-token",
    }
    calls = []

    monkeypatch.setattr(
        dhan_sdk, "dhan_credentials",
        lambda: dict(credentials)
    )

    async def connect(feed):
        calls.append(feed.access_token)

    async def sleep(seconds):
        return None

    monkeypatch.setattr(MarketFeed, "connect", connect)
    monkeypatch.setattr(asyncio, "sleep", sleep)

    context, factory = dhan_sdk.dhan_market_feed_class()
    feed = factory(context, [], "v2")

    async def receive_loop():
        await feed.connect()
        credentials["access_token"] = "rotated-token"
        try:
            await feed.connect()
        except Exception:
            pass

    monkeypatch.setattr(feed, "_run_async", receive_loop)

    try:
        with pytest.raises(
            dhan_sdk.DhanSdkUnavailable,
            match="credentials changed"
        ):
            feed.run()

        assert not feed._running
        assert calls == ["first-token"]
    finally:
        feed.loop.close()
        asyncio.set_event_loop(None)


def test_dhan_provider_releases_owned_event_loop(monkeypatch):
    import asyncio
    import pytest
    from Backend.infrastructure.market_data import dhan_provider

    loops = []
    state = {"fail": False}

    class Feed:
        Ticker = 15

        def __init__(self, context, instruments, version):
            self.loop = asyncio.new_event_loop()
            loops.append(self.loop)

        def run(self):
            if state["fail"]:
                raise RuntimeError("receive failed")

        def close_connection(self):
            assert not self.loop.is_closed()

    provider = dhan_provider.DhanProvider()

    monkeypatch.setattr(
        provider, "_require_configured", lambda: None
    )
    monkeypatch.setattr(
        provider, "resolve_instrument",
        lambda symbol: {
            "security_id": "13",
            "exchange_segment": "IDX_I",
        }
    )
    monkeypatch.setattr(
        dhan_provider, "dhan_market_feed_class",
        lambda: (object(), Feed)
    )

    provider.subscribe_ticks(["NIFTY"])
    assert loops[-1].is_closed()

    state["fail"] = True

    with pytest.raises(RuntimeError, match="receive failed"):
        provider.subscribe_ticks(["NIFTY"])

    assert loops[-1].is_closed()


def test_dhan_actual_sdk_loop_stops_on_stale_credentials(monkeypatch):
    import asyncio
    import pytest
    from dhanhq import MarketFeed
    from Backend.infrastructure.market_data import dhan_sdk

    credentials = {
        "client_id": "123",
        "access_token": "first-token",
    }
    connections = []
    sleeps = []

    monkeypatch.setattr(
        dhan_sdk, "dhan_credentials",
        lambda: dict(credentials)
    )

    async def connect(feed):
        connections.append(feed.access_token)
        feed.ws = object()

    async def receive(feed):
        credentials["access_token"] = "rotated-token"
        feed.ws = None
        return {"tick": 1}

    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) > 3:
            raise AssertionError("Unexpected reconnect loop")

    monkeypatch.setattr(MarketFeed, "connect", connect)
    monkeypatch.setattr(
        MarketFeed, "get_instrument_data", receive
    )
    monkeypatch.setattr(
        MarketFeed, "_is_ws_closed", lambda self: False
    )
    monkeypatch.setattr(asyncio, "sleep", sleep)

    context, factory = dhan_sdk.dhan_market_feed_class()
    feed = factory(context, [], "v2")

    try:
        with pytest.raises(
            dhan_sdk.DhanSdkUnavailable,
            match="credentials changed"
        ):
            feed.run()

        assert not feed._running
        assert connections == ["first-token"]
        assert len(sleeps) <= 2
    finally:
        feed.loop.close()
        asyncio.set_event_loop(None)


def test_dhan_provider_restores_previous_event_loop(monkeypatch):
    import asyncio
    from Backend.infrastructure.market_data import dhan_provider

    previous = asyncio.new_event_loop()
    asyncio.set_event_loop(previous)
    owned = []

    class Feed:
        Ticker = 15

        def __init__(self, context, instruments, version):
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            owned.append(self.loop)

        def run(self):
            pass

        def close_connection(self):
            pass

    provider = dhan_provider.DhanProvider()

    monkeypatch.setattr(
        provider, "_require_configured", lambda: None
    )
    monkeypatch.setattr(
        provider, "resolve_instrument",
        lambda symbol: {
            "security_id": "13",
            "exchange_segment": "IDX_I",
        }
    )
    monkeypatch.setattr(
        dhan_provider, "dhan_market_feed_class",
        lambda: (object(), Feed)
    )

    try:
        provider.subscribe_ticks(["NIFTY"])
        assert owned[-1].is_closed()
        assert asyncio.get_event_loop() is previous
        assert not previous.is_closed()
    finally:
        previous.close()
        asyncio.set_event_loop(None)


def test_dhan_provider_final_lifecycle_cleanup(monkeypatch):
    import asyncio
    import pytest
    from Backend.infrastructure.market_data import dhan_provider

    previous = asyncio.new_event_loop()
    asyncio.set_event_loop(previous)

    state = {"constructor_failure": False}
    owned = []
    tasks = []
    cancelled = []

    async def background():
        try:
            await asyncio.sleep(3600)
        finally:
            cancelled.append(True)

    class Feed:
        Ticker = 15

        def __init__(self, context, instruments, version):
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            owned.append(self.loop)

            if state["constructor_failure"]:
                raise RuntimeError("constructor failed")

        def run(self):
            task = self.loop.create_task(background())
            tasks.append(task)
            self.loop.run_until_complete(asyncio.sleep(0))

        def close_connection(self):
            pass

    provider = dhan_provider.DhanProvider()

    monkeypatch.setattr(
        provider, "_require_configured", lambda: None
    )
    monkeypatch.setattr(
        provider, "resolve_instrument",
        lambda symbol: {
            "security_id": "13",
            "exchange_segment": "IDX_I",
        }
    )
    monkeypatch.setattr(
        dhan_provider, "dhan_market_feed_class",
        lambda: (object(), Feed)
    )

    try:
        provider.subscribe_ticks(["NIFTY"])

        assert tasks[-1].cancelled()
        assert cancelled == [True]
        assert owned[-1].is_closed()
        assert asyncio.get_event_loop() is previous

        state["constructor_failure"] = True

        with pytest.raises(
            RuntimeError, match="constructor failed"
        ):
            provider.subscribe_ticks(["NIFTY"])

        assert owned[-1].is_closed()
        assert asyncio.get_event_loop() is previous
        assert not previous.is_closed()

    finally:
        previous.close()
        asyncio.set_event_loop(None)


def test_dhan_provider_generator_shutdown_timeout(monkeypatch):
    import asyncio
    import pytest
    from Backend.infrastructure.market_data import dhan_provider

    owned = []
    cancelled = []
    previous = asyncio.new_event_loop()
    asyncio.set_event_loop(previous)
    original_wait = asyncio.wait

    async def immediate_wait(tasks, *, timeout):
        assert timeout == 2
        return await original_wait(tasks, timeout=0)

    async def shutdown():
        try:
            await asyncio.Future()
        finally:
            cancelled.append(True)

    class Feed:
        Ticker = 15

        def __init__(self, context, instruments, version):
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            owned.append(self.loop)
            monkeypatch.setattr(self.loop, "shutdown_asyncgens", shutdown)

        def run(self):
            pass

        def close_connection(self):
            pass

    provider = dhan_provider.DhanProvider()
    monkeypatch.setattr(provider, "_require_configured", lambda: None)
    monkeypatch.setattr(provider, "resolve_instrument", lambda symbol: {
        "security_id": "13", "exchange_segment": "IDX_I",
    })
    monkeypatch.setattr(dhan_provider, "dhan_market_feed_class", lambda: (object(), Feed))
    monkeypatch.setattr(asyncio, "wait", immediate_wait)

    try:
        with pytest.raises(dhan_provider.MarketDataProviderError, match="shutdown timed out"):
            provider.subscribe_ticks(["NIFTY"])
        assert cancelled == [True]
        assert owned[-1].is_closed()
        assert asyncio.get_event_loop() is previous
        assert not previous.is_closed()
    finally:
        previous.close()
        asyncio.set_event_loop(None)


def test_dhan_active_receive_rejects_rotated_credentials(monkeypatch):
    import asyncio
    import pytest
    from dhanhq import MarketFeed
    from Backend.infrastructure.market_data import dhan_sdk

    credentials = {"client_id": "123", "access_token": "first-token"}
    calls = []
    monkeypatch.setattr(dhan_sdk, "dhan_credentials", lambda: dict(credentials))

    async def receive(feed):
        calls.append(True)
        credentials["access_token"] = "rotated-token"
        return {"tick": 1}

    monkeypatch.setattr(MarketFeed, "get_instrument_data", receive)
    context, factory = dhan_sdk.dhan_market_feed_class()
    feed = factory(context, [], "v2")
    try:
        with pytest.raises(dhan_sdk.DhanSdkUnavailable, match="credentials changed"):
            feed.loop.run_until_complete(feed.get_instrument_data())
        assert not feed._running
        with pytest.raises(dhan_sdk.DhanSdkUnavailable, match="credentials changed"):
            feed.loop.run_until_complete(feed.get_instrument_data())
        assert calls == [True]
    finally:
        feed.loop.close()
        asyncio.set_event_loop(None)


def test_dhan_stalled_sdk_io_rejects_rotated_credentials(monkeypatch):
    import asyncio
    import pytest
    from dhanhq import MarketFeed
    from Backend.infrastructure.market_data import dhan_sdk

    credentials = {"client_id": "123", "access_token": "first-token"}
    monkeypatch.setattr(dhan_sdk, "dhan_credentials", lambda: dict(credentials))

    for operation in ("connect", "get_instrument_data"):
        credentials["access_token"] = "first-token"
        events = []

        async def stalled(feed):
            try:
                events.append("started")
                credentials["access_token"] = "rotated-token"
                await asyncio.Future()
            finally:
                events.append("cancelled")

        with monkeypatch.context() as patch:
            patch.setattr(MarketFeed, operation, stalled)
            context, factory = dhan_sdk.dhan_market_feed_class()
            patch.setattr(factory, "_credential_poll_seconds", 0.01)
            feed = factory(context, [], "v2")
            try:
                with pytest.raises(dhan_sdk.DhanSdkUnavailable, match="credentials changed"):
                    feed.loop.run_until_complete(asyncio.wait_for(getattr(feed, operation)(), timeout=1))
                assert events == ["started", "cancelled"]
                assert not feed._running
                assert not asyncio.all_tasks(feed.loop)
            finally:
                feed.loop.close()
                asyncio.set_event_loop(None)


def test_dhan_inflight_connect_cannot_return_success_after_rotation(monkeypatch):
    import asyncio
    import pytest
    from dhanhq import MarketFeed
    from Backend.infrastructure.market_data import dhan_sdk

    credentials = {"client_id": "123", "access_token": "first-token"}
    monkeypatch.setattr(dhan_sdk, "dhan_credentials", lambda: dict(credentials))

    async def connect(feed):
        await asyncio.sleep(0)
        credentials["access_token"] = "rotated-token"

    monkeypatch.setattr(MarketFeed, "connect", connect)
    context, factory = dhan_sdk.dhan_market_feed_class()
    feed = factory(context, [], "v2")
    try:
        with pytest.raises(dhan_sdk.DhanSdkUnavailable, match="credentials changed"):
            feed.loop.run_until_complete(feed.connect())
        assert not feed._running
    finally:
        feed.loop.close()
        asyncio.set_event_loop(None)
