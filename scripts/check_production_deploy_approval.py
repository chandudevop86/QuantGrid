"""Fail-closed, read-only preflight for an explicitly authorized paper release."""

import json
import os
import re
import subprocess
from urllib.request import urlopen


# Support both the existing direct script entry point and package imports.
if __package__:
    from .release_ci_evidence import (
        REPOSITORY, REQUIRED_JOBS as REVIEW_JOBS, WORKFLOW_PATHS, verified_jobs,
    )
else:
    from release_ci_evidence import (
        REPOSITORY, REQUIRED_JOBS as REVIEW_JOBS, WORKFLOW_PATHS, verified_jobs,
    )

OWNER = "chandudevop86"
OWNER_ID = "216573508"
WORKFLOW_NAMES = {path.rsplit("/", 1)[-1]: name for name, path in WORKFLOW_PATHS.items()}
REQUIRED_JOBS = {filename: REVIEW_JOBS[name] for filename, name in WORKFLOW_NAMES.items()}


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
    if (not isinstance(entries, list) or type(payload["total_count"]) is not int
            or len(entries) != payload["total_count"]):
        raise DeploymentRefused(f"Incomplete or invalid GitHub {key} response")
    return entries


def verify_main(sha, api):
    if api(f"repos/{REPOSITORY}/git/ref/heads/main")["object"]["sha"] != sha:
        raise DeploymentRefused("Approved SHA is not current main")


def verify_workflows(sha, api):
    seen_run_ids = set()
    for workflow, name in WORKFLOW_NAMES.items():
        endpoint = (
            f"repos/{REPOSITORY}/actions/workflows/{workflow}/runs"
            f"?head_sha={sha}&branch=main&event=push&per_page=100"
        )
        runs = complete_list(api(endpoint), "workflow_runs")
        if not runs or any(
            run["head_sha"] != sha
            or run["head_branch"] != "main"
            or run["event"] != "push"
            or run["name"] != name
            or run["path"] != WORKFLOW_PATHS[name]
            or run["repository"]["full_name"] != REPOSITORY
            or type(run["id"]) is not int or run["id"] <= 0
            or type(run["run_number"]) is not int or run["run_number"] <= 0
            or type(run["run_attempt"]) is not int or run["run_attempt"] <= 0
            for run in runs
        ):
            raise DeploymentRefused(f"{workflow}: missing or mismatched exact-main push run")
        run_ids = {run["id"] for run in runs}
        run_numbers = {run["run_number"] for run in runs}
        # A run number uniquely identifies a workflow run; attempts rerun that
        # same ID. Ties between distinct IDs are ambiguous even if both pass.
        if (len(run_ids) != len(runs) or len(run_numbers) != len(runs)
                or seen_run_ids.intersection(run_ids)):
            raise DeploymentRefused(f"{workflow}: duplicate or ambiguous run records")
        seen_run_ids.update(run_ids)
        latest = max(runs, key=lambda run: (run["run_number"], run["run_attempt"]))
        if latest["status"] != "completed" or latest["conclusion"] != "success":
            raise DeploymentRefused(f"{workflow}: latest attempt did not pass")
        run_id, attempt = latest["id"], latest["run_attempt"]
        payload = api(f"repos/{REPOSITORY}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
        if not verified_jobs(payload, latest, sha):
            raise DeploymentRefused(f"{workflow}: missing, unsuccessful or mismatched jobs/mandatory steps")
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
