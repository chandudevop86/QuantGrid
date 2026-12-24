from __future__ import annotations

import json
import os
import base64
import hashlib
import threading
import stat
import time
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from Backend.infrastructure.http_safety import require_https_url
from Backend.core.credential_lock import DHAN_CREDENTIAL_LOCK


DHAN_PROFILE_URL = "https://api.dhan.co/v2/profile"

_PROFILE_CACHE_LOCK = threading.Lock()
_PROFILE_CACHE: dict[str, Any] = {"key": None, "expires_at": 0.0, "status": None}


def _masked(value: str | None) -> str | None:
    if not value:
        return None
    if len(value) <= 6:
        return "***"
    return f"{value[:3]}...{value[-3:]}"


def dhan_credentials() -> dict[str, str | None]:
    with DHAN_CREDENTIAL_LOCK:
        shared = os.getenv("QUANTGRID_DHAN_SHARED_ENV_FILE")
        if shared:
            return _read_shared_credentials(shared)
        return {
            "client_id": os.getenv("QUANTGRID_BROKER_CLIENT_ID") or os.getenv("DHAN_CLIENT_ID"),
            "access_token": os.getenv("QUANTGRID_BROKER_ACCESS_TOKEN") or os.getenv("DHAN_ACCESS_TOKEN"),
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _base_status(*, connected: bool, authenticated: bool, error: str | None, message: str, client_id: str | None = None) -> dict[str, Any]:
    return {
        "provider": "dhan",
        "configured": authenticated,
        "connected": connected,
        "authenticated": authenticated,
        "paper_only": True,
        "paper_mode": True,
        "last_checked": _now_iso(),
        "error": error,
        "message": message,
        "client_id": _masked(client_id),
    }


def _jwt_expired(token: str) -> bool:
    try:
        parts = token.split(".")
        if len(parts) < 2:
            return False
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(payload.encode("ascii")))
        exp = int(decoded.get("exp") or 0)
        return bool(exp and exp <= int(time.time()))
    except Exception:
        return False


def check_dhan_profile(timeout: float = 8.0) -> dict[str, Any]:
    return _check_dhan_profile(dhan_credentials(), timeout=timeout)


def validate_dhan_credentials(credentials: dict[str, str | None], timeout: float = 8.0) -> dict[str, Any]:
    """Validate a candidate without changing process credentials or the shared cache."""
    return _check_dhan_profile(credentials, timeout=timeout)


def _check_dhan_profile(credentials: dict[str, str | None], *, timeout: float) -> dict[str, Any]:
    client_id = credentials["client_id"]
    access_token = credentials["access_token"]
    if not client_id:
        return _base_status(
            connected=False,
            authenticated=False,
            error="missing_client_id",
            message="Dhan client ID is not configured.",
            client_id=None,
        )
    if not access_token:
        return _base_status(
            connected=False,
            authenticated=False,
            error="token_missing",
            message="Dhan access token is not configured.",
            client_id=client_id,
        )
    if _jwt_expired(access_token):
        return _base_status(
            connected=False,
            authenticated=False,
            error="token_expired",
            message="Dhan access token is expired. Generate a fresh session token.",
            client_id=client_id,
        )

    profile_url = require_https_url(DHAN_PROFILE_URL, allowed_hosts={"api.dhan.co"})
    request = Request(
        profile_url,
        headers={
            "access-token": access_token,
            "Accept": "application/json",
            "User-Agent": "QuantGrid/1.0",
        },
    )

    try:
        with urlopen(request, timeout=timeout) as response:  # nosec B310
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        error = "invalid_token" if exc.code in {401, 403} else f"http_{exc.code}"
        return _base_status(
            connected=False,
            authenticated=False,
            error=error,
            message=("Dhan rejected the configured token." if error == "invalid_token"
                     else f"Dhan profile API returned HTTP {exc.code}."),
            client_id=client_id,
        )
    except TimeoutError:
        return _base_status(
            connected=False,
            authenticated=False,
            error="api_timeout",
            message="Dhan profile API timed out.",
            client_id=client_id,
        )
    except URLError as exc:
        timed_out = isinstance(exc.reason, TimeoutError)
        return _base_status(
            connected=False,
            authenticated=False,
            error="api_timeout" if timed_out else "api_unavailable",
            message="Dhan profile API timed out." if timed_out else "Could not reach Dhan profile API.",
            client_id=client_id,
        )
    except (OSError, ValueError):
        return _base_status(
            connected=False,
            authenticated=False,
            error="api_unavailable",
            message="Could not reach Dhan profile API.",
            client_id=client_id,
        )

    if not isinstance(payload, dict) or payload.get("dhanClientId") != client_id:
        return _base_status(
            connected=False,
            authenticated=False,
            error="account_identity_unverified",
            message="Dhan profile did not verify the configured account identity.",
            client_id=client_id,
        )

    if _jwt_expired(access_token):
        return _base_status(
            connected=False,
            authenticated=False,
            error="token_expired",
            message="Dhan access token is expired. Generate a fresh session token.",
            client_id=client_id,
        )

    status = _base_status(
        connected=True,
        authenticated=True,
        error=None,
        message="Dhan credentials are valid. Execution remains paper-only unless live trading is explicitly enabled.",
        client_id=client_id,
    )
    status["account_name"] = payload.get("clientName")
    return status


def cached_dhan_profile(timeout: float = 3.0, max_age_seconds: float = 30.0) -> dict[str, Any]:
    """Return recent profile health without repeatedly calling Dhan from dashboard polling."""
    credentials = dhan_credentials()
    identity = "\0".join((credentials["client_id"] or "", credentials["access_token"] or ""))
    cache_key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    now = time.monotonic()

    with _PROFILE_CACHE_LOCK:
        cached = _PROFILE_CACHE["status"]
        if (_PROFILE_CACHE["key"] == cache_key and now < float(_PROFILE_CACHE["expires_at"])
                and not _jwt_expired(credentials["access_token"] or "")):
            return dict(cached)
        status = _check_dhan_profile(credentials, timeout=timeout)
        _PROFILE_CACHE.update(
            key=cache_key,
            expires_at=now + max(0.0, float(max_age_seconds)),
            status=dict(status),
        )
        return status


def _read_shared_credentials(path: str) -> dict[str, str | None]:
    """Read one atomic file snapshot; never fall back to stale process credentials."""
    missing = {"client_id": None, "access_token": None}
    keys = {"QUANTGRID_BROKER_CLIENT_ID": "client_id", "QUANTGRID_BROKER_ACCESS_TOKEN": "access_token"}
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                return missing
            raw = stream.read(262145)
        if len(raw) > 262144:
            return missing
        values = {}
        for line in raw.decode("utf-8").splitlines():
            key, sep, value = line.partition("=")
            key = key.strip()
            if sep and key in keys:
                name = keys[key]
                value = value.strip()
                if name in values or not value or any(ch.isspace() or ch in "\\\"'\x00" for ch in value):
                    return missing
                values[name] = value
        return values if set(values) == set(missing) else missing
    except (OSError, ValueError):
        return missing
