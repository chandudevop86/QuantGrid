"""Publish structured V4 execution evidence from an authorized local caller."""
import fcntl
import json
import os
import re
import sys
import tempfile
from pathlib import Path

STATE = Path("/var/lib/quantgrid/engineering")
KINDS = {"fix_committed", "ci_failed", "ci_recovered", "agent_upgraded", "p0_detected"}


def publish(event, state_dir=STATE):
    if not isinstance(event, dict) or set(event) != {"kind", "pr", "sha", "run_id"}:
        raise ValueError("invalid event schema")
    if not isinstance(event["kind"], str) or event["kind"] not in KINDS or type(event["pr"]) is not int or not 1 <= event["pr"] <= 1000000:
        raise ValueError("invalid event identity")
    if not isinstance(event["sha"], str) or not re.fullmatch(r"[a-f0-9]{40}", event["sha"]):
        raise ValueError("invalid commit")
    if not isinstance(event["run_id"], str) or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", event["run_id"]):
        raise ValueError("invalid run ID")
    path = state_dir / "engineering-events.json"
    with (state_dir / "v4-publisher.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with path.open("rb") as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError("oversized event history")
            previous = json.loads(raw)
            if not isinstance(previous, list) or len(previous) > 100:
                raise ValueError("invalid event history")
        except FileNotFoundError:
            previous = []
        if event in previous:
            return False
        fd, temporary = tempfile.mkstemp(dir=state_dir)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump((previous + [event])[-100:], stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            directory_fd = os.open(state_dir, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return True


if __name__ == "__main__":
    try:
        raw = sys.stdin.buffer.read(4097)
        if len(raw) > 4096:
            raise ValueError("oversized event")
        publish(json.loads(raw))
    except Exception:
        raise SystemExit("V4 event publication rejected")
