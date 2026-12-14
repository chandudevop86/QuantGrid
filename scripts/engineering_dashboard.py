"""Read-only GitHub engineering evidence producer; no repository or broker writes."""
import json
import os
import re
import tempfile
import urllib.request
from pathlib import Path
from datetime import datetime, timezone

from watchdog_ai import NoRedirect, STATE

ROOT = "https://api.github.com/repos/chandudevop86/QuantGrid"
GATES = {"CI", "Security", "CodeQL Advanced", "Ethical Hacker Agent",
         "AI readiness validation", "Isolated PostgreSQL Reservation Tests"}


def github_json(path):
    token = os.getenv("QUANTGRID_GITHUB_READ_TOKEN", "")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "QuantGrid-dashboard"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(ROOT + path, headers=headers)
    with urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(request, timeout=5) as response:
        raw = response.read(2000001)
        if len(raw) > 2000000 or response.status != 200:
            raise ValueError("invalid GitHub response")
        return json.loads(raw)


def collect(fetch=github_json):
    pulls = fetch("/pulls?state=open&per_page=100")
    if not isinstance(pulls, list) or len(pulls) >= 100:
        raise ValueError("incomplete PR inventory")
    rows = []
    for pull in pulls:
        number, sha = pull["number"], pull["head"]["sha"]
        if type(number) is not int or number < 1 or not re.fullmatch(r"[a-f0-9]{40}", sha):
            raise ValueError("invalid PR identity")
        # Limit to active corrective and dashboard branches, not historical backlog.
        if number < 231:
            continue
        data = fetch("/actions/runs?head_sha=" + sha + "&per_page=100")
        runs = data["workflow_runs"]
        if data["total_count"] > len(runs):
            raise ValueError("incomplete workflow inventory")
        latest = {}
        for run in runs:
            name = run["name"]
            if name in GATES and run["head_sha"] == sha and name not in latest:
                latest[name] = run
        passed = sum(r["status"] == "completed" and r["conclusion"] == "success" for r in latest.values())
        failed = sum(r["status"] == "completed" and r["conclusion"] in {"failure", "timed_out", "action_required"} for r in latest.values())
        rows.append({"pr": number, "sha": sha, "passed": passed, "failed": failed})
    return {"observed_at": datetime.now(timezone.utc).isoformat(), "open_prs": len(pulls), "rows": rows}


def events_for(snapshot, previous):
    old = {r["pr"]: r for r in previous.get("rows", [])}
    events = []
    for row in snapshot["rows"]:
        prior = old.get(row["pr"])
        identity = {"pr": row["pr"], "sha": row["sha"]}
        if prior is None or prior["sha"] != row["sha"]:
            events.append(dict(identity, kind="fix_committed"))
        if row["failed"] and (prior is None or prior["sha"] != row["sha"] or not prior["failed"]):
            events.append(dict(identity, kind="ci_failed"))
        if prior and prior["sha"] == row["sha"] and prior["failed"] and row["passed"] == 6:
            events.append(dict(identity, kind="ci_recovered"))
    return events


def publish(state_dir=STATE / 'engineering', fetch=github_json):
    # Run as a trusted local producer, separate from watchdog latency.
    import fcntl
    with (state_dir / "engineering-producer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = state_dir / "engineering-dashboard.json"
        try:
            previous = json.loads(path.read_text())
        except FileNotFoundError:
            previous = {}
        snapshot = collect(fetch)
        snapshot["events"] = (previous.get("events", []) + events_for(snapshot, previous))[-100:]
        fd, temporary = tempfile.mkstemp(dir=state_dir)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(snapshot, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        publish()
    except Exception:
        raise SystemExit("Engineering evidence collection failed")
