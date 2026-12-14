"""Explicitly invoked, paper-safe Dhan Web token renewal coordinator."""
import base64
import fcntl
import hashlib
import json
import os
import time
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

from Backend.infrastructure.broker.dhan_status import _read_shared_credentials, validate_dhan_credentials


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def expiry(token):
    try:
        payload = token.split(".")[1]
        return int(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"])
    except (ValueError, KeyError, IndexError, TypeError):
        return 0


def renew_request(credentials):
    request = Request("https://api.dhan.co/v2/RenewToken", headers={
        "access-token": credentials["access_token"], "dhanClientId": credentials["client_id"],
        "Accept": "application/json"}, method="GET")
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=10) as response:
        raw = response.read(65537)
        if response.status != 200 or len(raw) > 65536:
            raise ValueError("renewal response rejected")
        return json.loads(raw)


def renew_once(path, *, request=renew_request, validate=validate_dhan_credentials, clock=time.time):
    if os.getenv("QUANTGRID_DHAN_RENEWAL_ENABLED") != "true" or os.getenv("QUANTGRID_DHAN_TOKEN_ORIGIN") != "dhan_web":
        return "disabled"
    from Backend.presentation.api.broker_api import _write_env_values_locked
    path = Path(path)
    lock = path.with_name(path.name + ".lock")
    fence = path.with_name(path.name + ".renewal-pending")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        credentials = _read_shared_credentials(str(path))
        token = credentials["access_token"]
        if not token or not credentials["client_id"]:
            return "credentials_unavailable"
        remaining = expiry(token) - clock()
        if remaining <= 0:
            return "manual_login_required"
        if remaining > 7200:
            return "not_due"
        # Durable fence BEFORE the destructive request. Operator must reconcile
        # uncertain outcomes; never retry automatically after a crash.
        try:
            marker = os.open(fence, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            return "reconciliation_required"
        with os.fdopen(marker, "w") as stream:
            stream.write(hashlib.sha256(token.encode()).hexdigest())
            stream.flush()
            os.fsync(stream.fileno())
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
            try:
                result = request(credentials)
                replacement = result["accessToken"]
                if not isinstance(replacement, str) or replacement == token or expiry(replacement) <= expiry(token):
                    return "reconciliation_required"
                if any(ch.isspace() or ch in "\\\"'\x00" for ch in replacement):
                    return "reconciliation_required"
                candidate = {"client_id": credentials["client_id"], "access_token": replacement}
                status = validate(candidate)
                if not status.get("authenticated") or not status.get("connected"):
                    return "reconciliation_required"
                _write_env_values_locked(path, {"QUANTGRID_BROKER_ACCESS_TOKEN": replacement})
                fence.unlink()
                os.fsync(directory)
                return "renewed"
            except Exception:
                return "reconciliation_required"
        finally:
            os.close(directory)
    except BlockingIOError:
        return "busy"
    finally:
        os.close(fd)
