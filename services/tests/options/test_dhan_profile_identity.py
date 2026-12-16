import json
from unittest.mock import MagicMock

import pytest

from Backend.infrastructure.broker import dhan_status


@pytest.mark.parametrize("payload", [{}, [], None, {"dhanClientId": "other"}, {"dhanClientId": 123}, {"dhanClientId": "expected"}])
def test_profile_requires_exact_account_identity(monkeypatch, payload):
    monkeypatch.setattr(dhan_status, "dhan_credentials", lambda: {
        "client_id": "expected", "access_token": "test-token",
    })
    response = MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(payload).encode()
    monkeypatch.setattr(dhan_status, "urlopen", lambda *args, **kwargs: response)
    result = dhan_status.check_dhan_profile()
    valid = payload == {"dhanClientId": "expected"}
    assert result["connected"] is valid
    assert result["authenticated"] is valid
    assert result["paper_only"] is True
    if not valid:
        assert result["error"] == "account_identity_unverified"


def test_cached_profile_does_not_hide_token_expiry(monkeypatch):
    import base64

    encoded = base64.urlsafe_b64encode(json.dumps({"exp": 100}).encode()).decode().rstrip("=")
    token = "header." + encoded + ".signature"
    monkeypatch.setattr(dhan_status, "dhan_credentials", lambda: {
        "client_id": "expected", "access_token": token,
    })
    monkeypatch.setattr(dhan_status, "_PROFILE_CACHE", {"key": None, "expires_at": 0.0, "status": None})
    clock = MagicMock(return_value=99)
    monkeypatch.setattr(dhan_status.time, "time", clock)
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b'{"dhanClientId":"expected"}'
    request = MagicMock(return_value=response)
    monkeypatch.setattr(dhan_status, "urlopen", request)
    assert dhan_status.cached_dhan_profile()["connected"] is True
    clock.return_value = 101
    result = dhan_status.cached_dhan_profile()
    assert result["connected"] is False
    assert result["error"] == "token_expired"
    assert request.call_count == 1
