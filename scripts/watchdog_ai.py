"""Opt-in host AI diagnostics and transition-only Telegram notifications."""
import fcntl
import json
import os
import re
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from datetime import datetime, timezone, timedelta, time

ROOT = Path(__file__).resolve().parents[1]
STATE = Path("/var/lib/quantgrid")


def market_expected(now, holidays):
    clock = now.astimezone(timezone(timedelta(hours=5, minutes=30)))
    return (clock.weekday() < 5 and clock.date().isoformat() not in holidays
            and time(9, 35) <= clock.time().replace(tzinfo=None) < time(15, 30))


def ai_status():
    try:
        result = subprocess.run(
            ["/root/venv/bin/python", str(ROOT / "services/ai-agent-service/monitor_cli.py")],
            capture_output=True, text=True, timeout=25, check=False,
            env={k: os.environ[k] for k in ("QUANTGRID_AI_READ_DATABASE_URL",
                 "QUANTGRID_OPTION_PAPER_LEDGER", "QUANTGRID_NSE_HOLIDAYS") if k in os.environ})
        if len(result.stdout) > 4096:
            raise ValueError("oversized monitor response")
        data = json.loads(result.stdout)
        if result.returncode != 0 or type(data.get("healthy")) is not bool:
            raise ValueError("invalid monitor")
        allowed = {"market_history_unavailable", "candle_history_not_recent",
                   "option_ledger_unavailable", "option_cost_history_incomplete"}
        alerts = data["alerts"]
        if not isinstance(alerts, list) or any(a not in allowed for a in alerts):
            raise ValueError("invalid alerts")
        if data["healthy"] != (not alerts):
            raise ValueError("inconsistent monitor")
        return {"name": "ai_monitor", "ok": not alerts,
                "reason": ",".join(sorted(set(alerts))) or "healthy"}
    except Exception:
        return {"name": "ai_monitor", "ok": False, "reason": "monitor_unavailable"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def telegram_status(report, *, state_dir=STATE):
    token = os.getenv("QUANTGRID_TELEGRAM_BOT_TOKEN", "")
    chat = os.getenv("QUANTGRID_TELEGRAM_CHAT_ID", "")
    if not token and not chat:
        return {"configured": False, "delivered": False}
    if not re.fullmatch(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,100}", token) or not re.fullmatch(r"-?[0-9]{1,20}", chat):
        return {"configured": True, "delivered": False, "reason": "invalid_configuration"}
    failures = sorted(str(c["name"])[:80] + ": " + str(c.get("reason", "unhealthy"))[:160]
                      for c in report["checks"] if not c["ok"])
    signature = {"chat": chat, "failures": failures}
    state = state_dir / "telegram-notification.json"
    temporary = None
    try:
        with (state_dir / "telegram-notification.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                previous = json.loads(state.read_text())
            except (OSError, ValueError):
                previous = None
            if not isinstance(previous, dict) or previous.get("chat") != chat:
                previous = {}
            prior_failures = previous.get("failures", [])
            if not isinstance(prior_failures, list):
                prior_failures = []
            prior_names = {line.partition(": ")[0] for line in prior_failures if isinstance(line, str)}
            failing = {str(c["name"])[:80] for c in report["checks"] if not c["ok"]}
            skipped = {"outside_market_hours", "worker_startup_grace", "progress_not_available"}
            healthy = {str(c["name"])[:80] for c in report["checks"]
                       if c["ok"] is True and c.get("reason") not in skipped}
            lines = failures.copy()
            for name in sorted(prior_names - failing):
                status = "Recovered" if name in healthy else "No longer reported"
                lines.append(f"{status}: {name}")
            if previous == signature or not lines:
                return {"configured": True, "delivered": False, "reason": "no_transition"}
            message = "QuantGrid watchdog: " + "\n".join(lines)
            request = urllib.request.Request(
                "https://api.telegram.org/bot" + token + "/sendMessage",
                data=json.dumps({"chat_id": chat, "text": message[:3500]}).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(request, timeout=5) as response:
                raw = response.read(65537)
                if len(raw) > 65536 or response.status != 200 or json.loads(raw).get("ok") is not True:
                    raise ValueError("delivery rejected")
            fd, temporary = tempfile.mkstemp(dir=state_dir)
            with os.fdopen(fd, "w") as stream:
                json.dump(signature, stream)
            os.replace(temporary, state)
            return {"configured": True, "delivered": True}
    except Exception:
        return {"configured": True, "delivered": False, "reason": "delivery_failed"}
    finally:
        if temporary:
            Path(temporary).unlink(missing_ok=True)
