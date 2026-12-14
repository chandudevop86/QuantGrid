"""Read-only daily host dashboard and structured engineering event delivery."""
import fcntl
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

from watchdog_ai import STATE, send_telegram_message

IST = timezone(timedelta(hours=5, minutes=30))
EVENTS = {"fix_committed", "ci_failed", "ci_recovered", "agent_upgraded", "p0_detected"}


def _event_message(event):
    if not isinstance(event, dict) or not isinstance(event.get("kind"), str) or event.get("kind") not in EVENTS:
        raise ValueError("invalid event")
    pr = event.get("pr")
    sha = event.get("sha")
    if type(pr) is not int or not 1 <= pr <= 1000000 or not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("invalid evidence")
    # Only structured, allowlisted fields; never relay arbitrary logs or secrets.
    run_id = event.get("run_id")
    if run_id is not None:
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", run_id):
            raise ValueError("invalid run ID")
        return f"QuantGrid V4 (publisher-reported): {event['kind']} | PR #{pr} | commit {sha[:12]} | run {run_id}"
    return f"QuantGrid engineering: {event['kind']} | PR #{pr} | commit {sha[:12]}"


def dashboard_notifications(report, *, state_dir=STATE, now=None, events=(), engineering=None):
    if os.getenv("QUANTGRID_TELEGRAM_DASHBOARD_ENABLED") != "true":
        return {"delivered": 0, "reason": "disabled"}
    token = os.getenv("QUANTGRID_TELEGRAM_BOT_TOKEN", "")
    chat = os.getenv("QUANTGRID_TELEGRAM_CHAT_ID", "")
    if not re.fullmatch(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,100}", token) or not re.fullmatch(r"-?[0-9]{1,20}", chat):
        return {"delivered": 0, "reason": "invalid_configuration"}
    clock = (now or datetime.now(timezone.utc)).astimezone(IST)
    day = clock.date().isoformat()
    state = state_dir / "telegram-dashboard.json"
    delivered = 0
    temporary = None
    try:
        with (state_dir / "telegram-dashboard.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                previous = json.loads(state.read_text())
            except FileNotFoundError:
                previous = {}
            if previous.get("chat") != chat:
                previous = {"chat": chat, "day": None, "events": []}
            pending = []
            if clock.hour >= 8 and previous.get("day") != day:
                checks = report["checks"]
                good = sum(c.get("ok") is True for c in checks)
                pending.append(("daily", day, f"QuantGrid Master Dashboard | {day} IST\nHost checks: {good}/{len(checks)} healthy\nRead-only watchdog; trading mode not independently verified.\n{engineering_summary(engineering, clock)}"))
            for event in events:
                message = _event_message(event)
                key = hashlib.sha256(message.encode()).hexdigest()
                if key not in previous["events"]:
                    pending.append(("event", key, message))
            for kind, key, message in pending:
                if kind == "event" and key in previous["events"]:
                    continue
                send_telegram_message(token, chat, message)
                if kind == "daily":
                    previous["day"] = key
                else:
                    previous["events"] = (previous["events"] + [key])[-2048:]
                fd, temporary = tempfile.mkstemp(dir=state_dir)
                with os.fdopen(fd, "w") as stream:
                    json.dump(previous, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, state)
                temporary = None
                delivered += 1
        return {"delivered": delivered, "reason": "sent" if delivered else "no_change"}
    except Exception:
        return {"delivered": delivered, "reason": "delivery_failed"}
    finally:
        if temporary:
            Path(temporary).unlink(missing_ok=True)


def read_engineering_events(state_dir=STATE / 'engineering'):
    """Read a bounded, trusted local snapshot supplied by an authorized producer."""
    try:
        with (state_dir / "engineering-events.json").open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            return ()
        events = json.loads(raw)
        if not isinstance(events, list) or len(events) > 100:
            return ()
        return [event for event in events if _valid_event(event)]
    except (OSError, ValueError):
        return ()


def _valid_event(event):
    try:
        _event_message(event)
        return True
    except ValueError:
        return False


def read_engineering_dashboard(state_dir=STATE / 'engineering'):
    try:
        with (state_dir / "engineering-dashboard.json").open("rb") as stream:
            raw = stream.read(131073)
        if len(raw) > 131072:
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def engineering_summary(data, now):
    try:
        age = (now - datetime.fromisoformat(data["observed_at"])).total_seconds()
        if not 0 <= age <= 7200:
            raise ValueError("stale")
        rows = data["rows"]
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError("invalid rows")
        lines = []
        for row in rows:
            pr, passed, failed = row["pr"], row["passed"], row["failed"]
            if any(type(v) is not int for v in (pr, passed, failed)) or not (pr > 0 and 0 <= passed <= 6 and 0 <= failed <= 6 - passed):
                raise ValueError("invalid counts")
            lines.append(f"PR #{pr}: {passed}/6 passed, {failed} failed")
        return "GitHub CI (observed):\n" + "\n".join(lines)
    except (KeyError, TypeError, ValueError, AttributeError):
        return "GitHub CI: unavailable or stale"
