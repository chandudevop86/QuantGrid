"""Read-only host watchdog. Never submits orders, restarts services, or exposes secrets."""
from __future__ import annotations
import json
import os
import subprocess
import sys
import tempfile
import time as monotonic_clock
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

SERVICES = ("quantgrid-backend", "quantgrid-worker", "postgresql", "redis-server")
HEALTH_URL = "http://127.0.0.1:8000/health"
IST = timezone(timedelta(hours=5, minutes=30))


def _worker_starting() -> bool:
    try:
        result = subprocess.run(
            ["systemctl", "show", "quantgrid-worker", "-p", "ActiveEnterTimestampMonotonic", "--value"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        entered = int(result.stdout.strip()) / 1_000_000
        grace = max(0, float(os.getenv("QUANTGRID_WATCHDOG_STARTUP_GRACE_SECONDS", "90")))
        return result.returncode == 0 and entered > 0 and 0 <= monotonic_clock.monotonic() - entered < grace
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False


def service_status(name: str) -> dict:
    try:
        p = subprocess.run(["systemctl", "is-active", name], capture_output=True,
                           text=True, timeout=5, check=False)
        return {"name": name, "ok": p.returncode == 0 and p.stdout.strip() == "active"}
    except (OSError, subprocess.TimeoutExpired):
        return {"name": name, "ok": False}


def api_status() -> dict:
    failure = {"name": "backend_api", "ok": False}
    try:
        request = urllib.request.Request(HEALTH_URL, headers={"X-Forwarded-Proto": "https"})
        with urllib.request.urlopen(request, timeout=5) as response:
            if response.status != 200:
                return dict(failure, reason="http_error")
            data = json.load(response)
        if not isinstance(data, dict) or not isinstance(data.get("services"), dict) or not data["services"]:
            return dict(failure, reason="invalid_health_response")
        # Only fixed labels may leave the health probe; never expose response contents.
        services = data["services"]
        unhealthy = [name for name, service in services.items()
                     if not isinstance(service, dict) or service.get("healthy") is not True]
        if unhealthy:
            allowed = {"db", "redis", "market_data", "strategy_engine", "websocket"}
            labels = sorted({name if name in allowed else "other" for name in unhealthy})
            return dict(failure, reason="unhealthy_services:" + ",".join(labels))
        if data.get("status") != "ok":
            return dict(failure, reason="application_unhealthy")
        return {"name": "backend_api", "ok": True}
    except urllib.error.HTTPError:
        return dict(failure, reason="http_error")
    except ValueError:
        return dict(failure, reason="invalid_health_response")
    except urllib.error.URLError as exc:
        return dict(failure, reason="api_timeout" if isinstance(exc.reason, TimeoutError) else "connection_failed")
    except TimeoutError:
        return dict(failure, reason="api_timeout")
    except OSError:
        return dict(failure, reason="connection_failed")


def broker_status() -> dict:
    try:
        request = urllib.request.Request(HEALTH_URL + "/broker-readiness",
                                         headers={"X-Forwarded-Proto": "https"})
        with urllib.request.urlopen(request, timeout=5) as response:
            data = json.load(response)
        ready = response.status == 200 and data.get("ready") is True
        allowed = {"token_expired", "token_missing", "invalid_token", "missing_client_id",
                   "api_timeout", "api_unavailable", "broker_unavailable", "broker_check_failed"}
        reason = data.get("reason")
        return {"name": "dhan_authentication", "ok": ready,
                "reason": "authenticated" if ready else reason if reason in allowed else "broker_unavailable"}
    except urllib.error.HTTPError:
        return {"name": "dhan_authentication", "ok": False, "reason": "broker_check_failed"}
    except urllib.error.URLError as exc:
        return {"name": "dhan_authentication", "ok": False, "reason": "api_timeout" if isinstance(exc.reason, TimeoutError) else "broker_check_failed"}
    except TimeoutError:
        return {"name": "dhan_authentication", "ok": False, "reason": "api_timeout"}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"name": "dhan_authentication", "ok": False, "reason": "broker_check_failed"}


def scanner_status(*, now: datetime | None = None) -> dict:
    clock = (now or datetime.now(timezone.utc)).astimezone(IST)
    path = Path(os.getenv("QUANTGRID_WORKER_PROGRESS_FILE", "/var/lib/quantgrid/worker-progress.json"))
    try:
        progress = json.loads(path.read_text())
        if not isinstance(progress, dict):
            raise ValueError("invalid progress")
    except (OSError, ValueError):
        progress = {}
    holidays = str(progress.get("holidays") or os.getenv("QUANTGRID_NSE_HOLIDAYS", "")).split(",")
    expected = (clock.weekday() < 5 and clock.date().isoformat() not in {item.strip() for item in holidays}
                and time(9, 15) <= clock.time().replace(tzinfo=None) < time(15, 30))
    if not expected:
        return {"name": "auto_paper_scanner", "ok": True, "reason": "outside_market_hours"}
    if not progress and _worker_starting():
        return {"name": "auto_paper_scanner", "ok": True, "reason": "worker_startup_grace"}
    try:
        threshold = max(60.0, float(os.getenv("QUANTGRID_WATCHDOG_SCAN_STALE_SECONDS", "300")))
        timestamps = [progress["last_progress_at"], progress.get("last_scan_completed_at", progress["started_at"])]
        ages = []
        for value in timestamps:
            observed = datetime.fromisoformat(value)
            if observed.tzinfo is None:
                raise ValueError("timezone required")
            ages.append((clock - observed).total_seconds())
    except (KeyError, TypeError, ValueError):
        return {"name": "auto_paper_scanner", "ok": False, "reason": "progress_missing_or_invalid"}
    if not progress.get("auto_paper_enabled"):
        return {"name": "auto_paper_scanner", "ok": False, "reason": "scanner_disabled"}
    if any(age < -5 or age > threshold for age in ages):
        return {"name": "auto_paper_scanner", "ok": False, "reason": "scan_progress_stale"}
    if progress.get("last_scan_status") == "opening_bar_pending":
        # A pending scan is not a successful scan. Accept the worker's bounded
        # first-bar deadline only for the current session; alert on expiry.
        try:
            deadline = datetime.fromisoformat(progress["opening_pending_until"])
            completed = datetime.fromisoformat(progress["last_scan_completed_at"])
            opening = datetime.combine(clock.date(), time(9, 15), IST)
            valid = (deadline.tzinfo is not None and completed.tzinfo is not None
                     and opening <= completed <= clock < deadline
                     and deadline <= opening + timedelta(seconds=threshold))
        except (KeyError, TypeError, ValueError, OverflowError):
            valid = False
        return {"name": "auto_paper_scanner", "ok": valid,
                "reason": "opening_bar_pending" if valid else "opening_bar_pending_expired_or_invalid"}
    failed = progress.get("last_scan_status") in {"failed", "partial_failure", "degraded"}
    return {"name": "auto_paper_scanner", "ok": not failed,
            "reason": "scan_failed" if failed else "progress_current"}


def notify_status(report: dict) -> dict:
    """Notify configured HTTPS webhook on failure changes and recovery."""
    destination = os.getenv("QUANTGRID_WATCHDOG_WEBHOOK_URL", "").strip()
    if not destination:
        return {"configured": False, "delivered": False}
    try:
        parsed = urllib.parse.urlsplit(destination)
    except ValueError:
        return {"configured": True, "delivered": False, "reason": "invalid_webhook_configuration"}
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return {"configured": True, "delivered": False, "reason": "invalid_webhook_configuration"}
    state_path = Path(os.getenv("QUANTGRID_WATCHDOG_NOTIFICATION_STATE", "/var/lib/quantgrid/watchdog-notification.json"))
    signature = {"healthy": report["healthy"], "failures": [
        {"name": check["name"], "reason": check.get("reason", "unhealthy")}
        for check in report["checks"] if not check["ok"]
    ]}
    try:
        previous = json.loads(state_path.read_text())
    except (OSError, ValueError):
        previous = None
    if previous == signature or previous is None and report["healthy"]:
        return {"configured": True, "delivered": False, "reason": "no_transition"}
    request = urllib.request.Request(destination, method="POST",
                                     data=json.dumps({"service": "QuantGrid", **report}).encode(),
                                     headers={"Content-Type": "application/json"})
    temporary = None
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            if not 200 <= response.status < 300:
                raise ValueError("webhook rejected report")
        descriptor, temporary = tempfile.mkstemp(prefix="watchdog-state-", dir=state_path.parent)
        with os.fdopen(descriptor, "w") as stream:
            json.dump(signature, stream, sort_keys=True)
        os.replace(temporary, state_path)
        return {"configured": True, "delivered": True}
    except (OSError, ValueError, urllib.error.URLError):
        return {"configured": True, "delivered": False, "reason": "delivery_failed"}
    finally:
        if temporary:
            Path(temporary).unlink(missing_ok=True)


def option_recovery_status() -> dict:
    path = Path(os.getenv("QUANTGRID_WORKER_PROGRESS_FILE", "/var/lib/quantgrid/worker-progress.json"))
    try:
        progress = json.loads(path.read_text())
        count = int(progress.get("option_recovery_count", 0))
        return {"name": "option_paper_recovery", "ok": count == 0,
                "reason": "positions_require_review" if count else "no_reported_recovery",
                "positions": count}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"name": "option_paper_recovery", "ok": True, "reason": "progress_not_available"}


def master_status() -> dict:
    failure = {"name": "trusted_option_master", "ok": False, "reason": "master_check_failed"}
    try:
        result = subprocess.run(
            ["/root/venv/bin/python", "-m", "Backend.application.options.master_readiness"],
            cwd="/root/QuantGrid/services/trading-service",
            env={"PATH": "/usr/bin:/bin", "QUANTGRID_ENV": "production"},
            capture_output=True, text=True, timeout=15, check=False,
        )
        if len(result.stdout) > 4096:
            return failure
        data = json.loads(result.stdout)
        allowed = {"master_missing_or_unsafe", "master_stale", "master_integrity_failed", "master_invalid"}
        if data.get("name") != failure["name"]:
            return failure
        if result.returncode == 0 and data.get("ok") is True and data.get("reason") == "master_current":
            return dict(failure, ok=True, reason="master_current")
        if result.returncode == 1 and data.get("ok") is False and data.get("reason") in allowed:
            return dict(failure, reason=data["reason"])
    except (OSError, ValueError, TypeError, AttributeError, subprocess.TimeoutExpired):
        pass
    return failure


def main() -> int:
    checks = [service_status(name) for name in SERVICES] + [api_status(), scanner_status(), option_recovery_status(), broker_status()]
    if os.getenv("QUANTGRID_AI_MONITOR_ENABLED") == "true":
        from watchdog_ai import ai_status
        checks.append(ai_status())
    if os.getenv("QUANTGRID_MASTER_MONITOR_ENABLED") == "true":
        checks.append(master_status())
    report = {"timestamp_utc": datetime.now(timezone.utc).isoformat(),
              "healthy": all(x["ok"] for x in checks), "checks": checks,
              "mode": "read_only_no_broker_orders_no_auto_restart"}
    if os.getenv("QUANTGRID_AI_MONITOR_ENABLED") == "true":
        temporary = None
        try:
            fd, temporary = tempfile.mkstemp(dir="/var/lib/quantgrid")
            with os.fdopen(fd, "w") as stream:
                json.dump({"timestamp_utc": report["timestamp_utc"], "healthy": report["healthy"]}, stream)
            os.replace(temporary, "/var/lib/quantgrid/ai-dashboard-status.json")
        except OSError:
            pass
        finally:
            if temporary:
                Path(temporary).unlink(missing_ok=True)
    report["notification"] = notify_status(report)
    from watchdog_ai import telegram_status
    report["telegram"] = telegram_status(report)
    print(json.dumps(report, separators=(",", ":")))
    return 0 if report["healthy"] else 1


if __name__ == "__main__":
    sys.exit(main())
