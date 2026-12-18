"""Fail-closed, read-only preflight for an explicitly authorized paper release."""

import json
import os
import re
import subprocess
from urllib.request import urlopen


REPOSITORY = "chandudevop86/QuantGrid"
OWNER = "chandudevop86"
OWNER_ID = "216573508"
REQUIRED_JOBS = {
    "ci.yml": {
        "ai-gateway", "ai-pgvector", "Backend quality gates",
        "Production Python 3.14 compatibility", "Frontend build",
        "Docker build validation", "Terraform validation",
    },
    "security.yml": {"DevSecOps security gates"},
    "codeql.yml": {"Analyze (python)", "Analyze (javascript-typescript)"},
    "ethical-hacker-agent.yml": {"defensive-scan"},
    "ai-readiness.yml": {"readiness"},
    "postgres-reservations.yml": {"postgres-reservations"},
}


class DeploymentRefused(RuntimeError):
    pass


def verify_request(env):
    expected = {
        "GITHUB_REPOSITORY": REPOSITORY,
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_ACTOR": OWNER,
        "GITHUB_ACTOR_ID": OWNER_ID,
        "GITHUB_TRIGGERING_ACTOR": OWNER,
        "GITHUB_RUN_ATTEMPT": "1",
        "PAPER_DEPLOY_APPROVED": "true",
    }
    for key, value in expected.items():
        if env.get(key) != value:
            raise DeploymentRefused(f"Invalid deployment authorization: {key}")
    sha = env.get("GITHUB_SHA", "")
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or env.get("APPROVED_SHA") != sha:
        raise DeploymentRefused("Approval must name the exact 40-character dispatch SHA")
    return sha


def github_api(endpoint):
    result = subprocess.run(
        ["gh", "api", endpoint], check=True, capture_output=True, text=True, timeout=30,
    )
    return json.loads(result.stdout)


def complete_list(payload, key):
    entries = payload[key]
    if not isinstance(entries, list) or len(entries) != payload["total_count"]:
        raise DeploymentRefused(f"Incomplete or invalid GitHub {key} response")
    return entries


def verify_main(sha, api):
    if api(f"repos/{REPOSITORY}/git/ref/heads/main")["object"]["sha"] != sha:
        raise DeploymentRefused("Approved SHA is not current main")


def verify_workflows(sha, api):
    for workflow, required_jobs in REQUIRED_JOBS.items():
        endpoint = (
            f"repos/{REPOSITORY}/actions/workflows/{workflow}/runs"
            f"?head_sha={sha}&branch=main&event=push&per_page=100"
        )
        runs = complete_list(api(endpoint), "workflow_runs")
        if not runs or any(
            run["head_sha"] != sha
            or run["head_branch"] != "main"
            or run["event"] != "push"
            for run in runs
        ):
            raise DeploymentRefused(f"{workflow}: missing or mismatched exact-main push run")
        latest = max(runs, key=lambda run: (run["run_number"], run["run_attempt"]))
        if latest["status"] != "completed" or latest["conclusion"] != "success":
            raise DeploymentRefused(f"{workflow}: latest attempt did not pass")
        run_id, attempt = latest["id"], latest["run_attempt"]
        jobs = complete_list(
            api(f"repos/{REPOSITORY}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"),
            "jobs",
        )
        names = [job["name"] for job in jobs]
        if (
            not required_jobs.issubset(names)
            or len(names) != len(set(names))
            or any(job["status"] != "completed" or job["conclusion"] != "success" for job in jobs)
        ):
            raise DeploymentRefused(f"{workflow}: required jobs missing or not successful")
        print(f"Verified {workflow}, run {run_id}, attempt {attempt}, SHA {sha}")


def public_health():
    with urlopen("https://quantgrid.info/api/health", timeout=15) as response:
        return json.load(response)


def verify_health(payload):
    if (
        payload.get("status") != "ok"
        or payload.get("database") != "connected"
        or payload.get("trading_mode") != "paper"
    ):
        raise DeploymentRefused("Current production health must be OK, connected, and paper-only")


def preflight(env, api, health):
    sha = verify_request(env)
    verify_main(sha, api)
    verify_workflows(sha, api)
    verify_health(health())
    verify_main(sha, api)
    return sha


if __name__ == "__main__":
    # Any API, transport, parse or validation failure exits nonzero. There
    # are no AWS permissions or production mutations in this preflight.
    approved = preflight(os.environ, github_api, public_health)
    print(f"Paper deployment preflight passed for {approved}")
