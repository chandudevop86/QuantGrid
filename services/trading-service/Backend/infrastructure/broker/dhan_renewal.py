"""Explicitly invoked, paper-safe Dhan Web token renewal coordinator."""
import base64
import fcntl
import hashlib
import json
import os
import time
import tempfile
import stat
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
    recovery = path.with_name(path.name + '.renewal-recovery')
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        credentials = _read_shared_credentials(str(path))
        token = credentials["access_token"]
        if not token or not credentials["client_id"]:
            return "credentials_unavailable"
        if fence.exists() or recovery.exists():
            return _recover(path, fence, recovery, credentials, validate, clock, _write_env_values_locked)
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
                _save_recovery(recovery, candidate, token, directory)
                return _recover(path, fence, recovery, credentials, validate, clock, _write_env_values_locked)
            except Exception:
                return "reconciliation_required"
        finally:
            os.close(directory)
    except BlockingIOError:
        return "busy"
    finally:
        os.close(fd)


def _save_recovery(path, candidate, old_token, directory):
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump({"candidate": candidate, "previous": hashlib.sha256(old_token.encode()).hexdigest()}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.fsync(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _recover(path, fence, recovery, credentials, validate, clock, publish):
    try:
        fd = os.open(recovery, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                return "reconciliation_required"
            raw = stream.read(65537)
        if len(raw) > 65536:
            return "reconciliation_required"
        record = json.loads(raw)
        candidate = record["candidate"]
        replacement = candidate["access_token"]
        if candidate["client_id"] != credentials["client_id"] or expiry(replacement) <= clock():
            return "reconciliation_required"
        if any(ch.isspace() or ch in "\\\"'\x00" for ch in replacement):
            return "reconciliation_required"
        if credentials["access_token"] != replacement and hashlib.sha256(credentials["access_token"].encode()).hexdigest() != record["previous"]:
            return "reconciliation_required"
        status = validate(candidate)
        if not status.get("authenticated") or not status.get("connected"):
            return "reconciliation_required"
        publish(path, {"QUANTGRID_BROKER_ACCESS_TOKEN": replacement})
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            # Keep the recoverable replacement until the pending fence is cleared.
            fence.unlink(missing_ok=True)
            os.fsync(directory)
            recovery.unlink()
            os.fsync(directory)
        finally:
            os.close(directory)
        return "renewed"
    except Exception:
        return "reconciliation_required"


if __name__ == "__main__":
    shared = os.getenv("QUANTGRID_DHAN_SHARED_ENV_FILE")
    if not shared:
        raise SystemExit("shared credential file not configured")
    outcome = renew_once(shared)
    print(outcome)
    raise SystemExit(0 if outcome in {"disabled", "not_due", "busy", "renewed"} else 1)
