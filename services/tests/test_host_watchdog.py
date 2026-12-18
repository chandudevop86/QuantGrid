"""Watchdog does not perform remediation or broker activity."""
import importlib.util
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "scripts/host_watchdog.py"


def _load():
    spec = importlib.util.spec_from_file_location("host_watchdog", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_service_status_reports_inactive(monkeypatch):
    m = _load()
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: Mock(returncode=3, stdout="inactive\n"))
    assert m.service_status("quantgrid-worker") == {"name": "quantgrid-worker", "ok": False}


def test_service_status_reports_active(monkeypatch):
    m = _load()
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: Mock(returncode=0, stdout="active\n"))
    assert m.service_status("quantgrid-backend")["ok"] is True


def test_watchdog_is_read_only():
    source = PATH.read_text()
    assert "systemctl\", \"restart" not in source
    assert "submit_order" not in source
    assert "broker.place" not in source
    assert "quantgrid-backend" in source
    assert "quantgrid-worker" in source


def test_api_status_requires_healthy_application_response(monkeypatch):
    module = _load()
    for payload, expected in [
        ({"status": "ok", "services": {"db": {"healthy": True}}}, True),
        ({"status": "degraded", "services": {"db": {"healthy": False}}}, False),
        ({"status": "ok", "services": {"db": {"healthy": False}}}, False),
        ({"status": "ok", "services": {}}, False),
        ({"unexpected": "response"}, False),
        ([], False),
    ]:
        response = io.BytesIO(json.dumps(payload).encode())
        response.status = 200
        monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: response)
        assert module.api_status()["ok"] is expected


def test_api_status_rejects_invalid_json(monkeypatch):
    module = _load()
    response = io.BytesIO(b"<html>frontend</html>")
    response.status = 200
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: response)
    assert module.api_status() == {"name": "backend_api", "ok": False, "reason": "invalid_health_response"}


def test_loopback_probe_supplies_https_proxy_header(monkeypatch):
    module = _load()
    response = io.BytesIO(json.dumps({
        "status": "ok", "services": {"db": {"healthy": True}},
    }).encode())
    response.status = 200

    def local_backend(request, **kwargs):
        assert request.full_url == "http://127.0.0.1:8000/health"
        assert request.get_header("X-forwarded-proto") == "https"
        return response

    monkeypatch.setattr(module.urllib.request, "urlopen", local_backend)
    assert module.api_status()["ok"] is True


def test_option_recovery_failure_remains_visible_outside_market_hours(monkeypatch, tmp_path):
    module = _load()
    path = tmp_path / "progress.json"
    monkeypatch.setenv("QUANTGRID_WORKER_PROGRESS_FILE", str(path))
    path.write_text(json.dumps({"option_recovery_count": 2}))
    check = module.option_recovery_status()
    assert check["ok"] is False
    assert check["positions"] == 2
    path.write_text(json.dumps({"option_recovery_count": 0}))
    assert module.option_recovery_status()["ok"] is True


def test_scanner_stall_is_checked_only_during_expected_session(monkeypatch, tmp_path):
    module = _load()
    path = tmp_path / "progress.json"
    monkeypatch.setenv("QUANTGRID_WORKER_PROGRESS_FILE", str(path))
    now = datetime(2026, 11, 23, 5, 0, tzinfo=timezone.utc)
    path.write_text(json.dumps({
        "started_at": (now - timedelta(hours=1)).isoformat(),
        "last_progress_at": now.isoformat(), "auto_paper_enabled": True,
        "last_scan_completed_at": (now - timedelta(minutes=10)).isoformat(),
        "last_scan_status": "completed", "holidays": "",
    }))
    assert module.scanner_status(now=now)["reason"] == "scan_progress_stale"
    assert module.scanner_status(now=now.replace(hour=12))["ok"] is True
    progress = json.loads(path.read_text())
    progress["holidays"] = "2026-11-23"
    path.write_text(json.dumps(progress))
    assert module.scanner_status(now=now)["ok"] is True
    progress.update(holidays="", last_scan_completed_at=now.isoformat())
    path.write_text(json.dumps(progress))
    assert module.scanner_status(now=now)["ok"] is True


def test_webhook_notifies_failure_change_and_recovery_without_repetition(monkeypatch, tmp_path):
    module = _load()
    monkeypatch.setenv("QUANTGRID_WATCHDOG_WEBHOOK_URL", "https://alerts.example.test/notify")
    monkeypatch.setenv("QUANTGRID_WATCHDOG_NOTIFICATION_STATE", str(tmp_path / "state.json"))
    sent = []

    def notify(request, **kwargs):
        sent.append(json.loads(request.data))
        response = io.BytesIO(b"")
        response.status = 204
        return response

    monkeypatch.setattr(module.urllib.request, "urlopen", notify)
    failure = {"healthy": False, "checks": [{"name": "auto_paper_scanner", "ok": False,
                                              "reason": "scan_progress_stale"}]}
    assert module.notify_status(failure)["delivered"] is True
    assert module.notify_status(failure)["delivered"] is False
    recovered = {"healthy": True, "checks": [{"name": "auto_paper_scanner", "ok": True}]}
    assert module.notify_status(recovered)["delivered"] is True
    assert [row["healthy"] for row in sent] == [False, True]


def test_webhook_destination_is_optional_and_failed_delivery_retries(monkeypatch, tmp_path):
    module = _load()
    monkeypatch.delenv("QUANTGRID_WATCHDOG_WEBHOOK_URL", raising=False)
    report = {"healthy": False, "checks": []}
    assert module.notify_status(report)["configured"] is False
    monkeypatch.setenv("QUANTGRID_WATCHDOG_WEBHOOK_URL", "https://alerts.example.test/notify")
    state = tmp_path / "state.json"
    monkeypatch.setenv("QUANTGRID_WATCHDOG_NOTIFICATION_STATE", str(state))
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k:
                        (_ for _ in ()).throw(OSError("offline")))
    assert module.notify_status(report)["reason"] == "delivery_failed"
    assert not state.exists()


def test_broker_readiness_sanitizes_and_reports_expiry(monkeypatch):
    module = _load()
    for payload, expected in [
        ({"ready": True}, (True, "authenticated")),
        ({"ready": False, "reason": "token_expired"}, (False, "token_expired")),
        ({"ready": False, "reason": "private detail"}, (False, "broker_unavailable")),
        ([], (False, "broker_check_failed")),
    ]:
        response = io.BytesIO(json.dumps(payload).encode())
        response.status = 200
        def probe(request, **kwargs):
            assert request.full_url == "http://127.0.0.1:8000/health/broker-readiness"
            assert request.get_header("X-forwarded-proto") == "https"
            return response
        monkeypatch.setattr(module.urllib.request, "urlopen", probe)
        result = module.broker_status()
        assert (result["ok"], result["reason"]) == expected


def test_broker_readiness_network_failure(monkeypatch):
    module = _load()
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k:
                        (_ for _ in ()).throw(OSError("offline")))
    assert module.broker_status() == {"name": "dhan_authentication", "ok": False,
                                      "reason": "broker_check_failed"}


def test_master_probe_sanitizes_results(monkeypatch):
    module = _load()
    for code, payload, expected in [
        (0, {"ok": True, "reason": "master_current"}, (True, "master_current")),
        (1, {"ok": False, "reason": "master_stale"}, (False, "master_stale")),
        (1, {"ok": False, "reason": "master_integrity_failed"}, (False, "master_integrity_failed")),
        (1, {"ok": False, "reason": "private detail"}, (False, "master_check_failed")),
        (0, {"ok": False, "reason": "master_stale"}, (False, "master_check_failed")),
        (1, {"ok": True, "reason": "master_current"}, (False, "master_check_failed")),
        (1, {"ok": False, "reason": []}, (False, "master_check_failed")),
    ]:
        def run(args, **kwargs):
            assert args[-1] == "Backend.application.options.master_readiness"
            assert kwargs["timeout"] == 15
            assert set(kwargs["env"]) == {"PATH", "QUANTGRID_ENV"}
            return Mock(returncode=code, stdout=json.dumps(dict(payload, name="trusted_option_master")))
        monkeypatch.setattr(module.subprocess, "run", run)
        result = module.master_status()
        assert (result["ok"], result["reason"]) == expected


def test_master_probe_timeout_and_invalid_output(monkeypatch):
    module = _load()
    def timeout(*args, **kwargs):
        raise module.subprocess.TimeoutExpired(args[0], 15)
    monkeypatch.setattr(module.subprocess, "run", timeout)
    assert module.master_status()["reason"] == "master_check_failed"
    for output in ("not json", "[]", "x" * 4097):
        monkeypatch.setattr(module.subprocess, "run", lambda *a, **k: Mock(returncode=0, stdout=output))
        assert module.master_status()["reason"] == "master_check_failed"


def test_master_monitor_opt_in_and_notification_report(monkeypatch, capsys):
    import sys
    module = _load()
    monkeypatch.delenv("QUANTGRID_AI_MONITOR_ENABLED", raising=False)
    monkeypatch.delenv("QUANTGRID_MASTER_MONITOR_ENABLED", raising=False)
    monkeypatch.setattr(module, "service_status", lambda name: dict(name=name, ok=True))
    for name in ("api_status", "scanner_status", "option_recovery_status", "broker_status"):
        monkeypatch.setattr(module, name, lambda name=name: dict(name=name, ok=True))
    probe = Mock(return_value=dict(name="trusted_option_master", ok=False, reason="master_stale"))
    monkeypatch.setattr(module, "master_status", probe)
    telegram = Mock(return_value={"delivered": True})
    monkeypatch.setitem(sys.modules, "watchdog_ai", Mock(telegram_status=telegram))
    monkeypatch.setattr(module, "notify_status", lambda report: {})
    assert module.main() == 0
    probe.assert_not_called()
    monkeypatch.setenv("QUANTGRID_MASTER_MONITOR_ENABLED", "true")
    assert module.main() == 1
    assert probe.call_count == 1
    assert telegram.call_args.args[0]["checks"][-1]["reason"] == "master_stale"
    probe.return_value = dict(name="trusted_option_master", ok=True, reason="master_current")
    assert module.main() == 0
    assert telegram.call_args.args[0]["healthy"] is True
    capsys.readouterr()


def test_api_status_reports_market_data_failure_without_leaking_payload(monkeypatch):
    module = _load()
    payload = {"status": "degraded", "services": {
        "db": {"healthy": True},
        "market_data": {"healthy": False, "message": "private detail"},
        "private identifier": {"healthy": False},
    }}
    response = io.BytesIO(json.dumps(payload).encode())
    response.status = 200
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *a, **k: response)
    assert module.api_status() == {
        "name": "backend_api", "ok": False,
        "reason": "unhealthy_services:market_data,other",
    }


def test_api_status_distinguishes_connection_failure(monkeypatch):
    module = _load()
    def offline(*args, **kwargs):
        raise OSError("private detail")
    monkeypatch.setattr(module.urllib.request, "urlopen", offline)
    assert module.api_status()["reason"] == "connection_failed"


def test_watchdog_transport_timeouts_remain_unhealthy(monkeypatch):
    module = _load()
    for error in (TimeoutError(), module.urllib.error.URLError(TimeoutError())):
        def fail(*args, **kwargs):
            raise error
        monkeypatch.setattr(module.urllib.request, "urlopen", fail)
        for probe in (module.api_status, module.broker_status):
            result = probe()
            assert result["ok"] is False
            assert result["reason"] == "api_timeout"


def test_watchdog_connection_refusal_is_not_timeout(monkeypatch):
    module = _load()
    def fail(*args, **kwargs):
        raise module.urllib.error.URLError(ConnectionRefusedError())
    monkeypatch.setattr(module.urllib.request, "urlopen", fail)
    assert module.api_status()["reason"] == "connection_failed"
    assert module.broker_status()["reason"] == "broker_check_failed"


def test_opening_pending_does_not_mask_dhan_outage(monkeypatch):
    module = _load()

    def probe(request, **kwargs):
        if request.full_url.endswith("/broker-readiness"):
            payload = {"ready": False, "reason": "api_unavailable"}
        else:
            payload = {"status": "ok", "services": {"market_data": {
                "healthy": True, "session": {"reason": "opening_bar_pending", "execution_fresh": False},
            }}}
        response = io.BytesIO(json.dumps(payload).encode())
        response.status = 200
        return response

    monkeypatch.setattr(module.urllib.request, "urlopen", probe)
    assert module.api_status()["ok"] is True
    broker = module.broker_status()
    assert broker["ok"] is False
    assert broker["reason"] == "api_unavailable"
    assert not all(check["ok"] for check in (module.api_status(), broker))


def test_shared_ingestion_outage_reaches_watchdog_and_recovers(monkeypatch):
    from Backend.application.market_data_readiness import apply_ingestion_outcome, publish_ingestion_outcome
    from Backend.application.redis_service import redis_service
    module = _load()
    shared = {}
    def write(key, payload, *, ttl_seconds):
        shared[key] = payload
        return True
    monkeypatch.setattr(redis_service, "set_json", write)
    monkeypatch.setattr(redis_service, "get_json", shared.get)
    def probe(*args, **kwargs):
        readiness = apply_ingestion_outcome(
            {"healthy": True, "execution_fresh": False, "reason": "opening_bar_pending"},
            "NIFTY", "1m")
        response = io.BytesIO(json.dumps({
            "status": "ok" if readiness["healthy"] else "degraded",
            "services": {"market_data": readiness},
        }).encode())
        response.status = 200
        return response
    monkeypatch.setattr(module.urllib.request, "urlopen", probe)
    assert publish_ingestion_outcome("NIFTY", "1m", False)
    assert module.api_status() == {
        "name": "backend_api", "ok": False, "reason": "unhealthy_services:market_data"}
    assert publish_ingestion_outcome("NIFTY", "1m", True)
    assert module.api_status()["ok"] is True


def test_scanner_pending_deadline_fails_closed_after_opening_window(monkeypatch, tmp_path):
    module = _load()
    path = tmp_path / "progress.json"
    monkeypatch.setenv("QUANTGRID_WORKER_PROGRESS_FILE", str(path))
    monkeypatch.setenv("QUANTGRID_WATCHDOG_SCAN_STALE_SECONDS", "300")
    now = datetime.fromisoformat("2026-12-18T03:45:30+00:00")
    deadline = datetime.fromisoformat("2026-12-18T03:47:00+00:00")
    progress = {
        "started_at": (now - timedelta(hours=1)).isoformat(),
        "last_progress_at": now.isoformat(), "auto_paper_enabled": True,
        "last_scan_completed_at": now.isoformat(), "last_scan_status": "opening_bar_pending",
        "opening_pending_until": deadline.isoformat(), "holidays": "",
    }
    path.write_text(json.dumps(progress))
    assert module.scanner_status(now=now) == {
        "name": "auto_paper_scanner", "ok": True, "reason": "opening_bar_pending",
    }
    assert module.scanner_status(now=deadline)["ok"] is False
    for bad in (None, "invalid", "2026-12-18T09:17:00", "2026-12-18T03:55:00+00:00"):
        progress["opening_pending_until"] = bad
        path.write_text(json.dumps(progress))
        assert module.scanner_status(now=now)["ok"] is False

    progress.update(last_scan_status="degraded", opening_pending_until=deadline.isoformat())
    path.write_text(json.dumps(progress))
    assert module.scanner_status(now=now)["reason"] == "scan_failed"
