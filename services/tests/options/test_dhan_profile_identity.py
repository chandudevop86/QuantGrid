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
