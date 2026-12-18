"""Executive-side evidence validation; not a permission or merge boundary.

The executive supplies trusted service adapters, never PR-provided functions or
files. A read-only instruction is not tool-enforced permission isolation.
"""
import hashlib
import json

from scripts.independent_review_contract import GATES, validate_review
from scripts.independent_review_provenance import recorded_review_run


REPOSITORY = "chandudevop86/QuantGrid"
WORKFLOW_PATHS = {
    "CI": ".github/workflows/ci.yml",
    "Security": ".github/workflows/security.yml",
    "CodeQL Advanced": ".github/workflows/codeql.yml",
    "Ethical Hacker Agent": ".github/workflows/ethical-hacker-agent.yml",
    "AI readiness validation": ".github/workflows/ai-readiness.yml",
    "Isolated PostgreSQL Reservation Tests": ".github/workflows/postgres-reservations.yml",
    "Independent review contract tests": ".github/workflows/independent-review-contract.yml",
}

REQUIRED_JOBS = {
    "CI": {
        "ai-gateway", "ai-pgvector", "Backend quality gates",
        "Production Python 3.14 compatibility", "Frontend build",
        "Docker build validation", "Terraform validation",
    },
    "Security": {"DevSecOps security gates"},
    "CodeQL Advanced": {"Analyze (python)", "Analyze (javascript-typescript)"},
    "Ethical Hacker Agent": {"defensive-scan"},
    "AI readiness validation": {"readiness"},
    "Isolated PostgreSQL Reservation Tests": {"postgres-reservations"},
    "Independent review contract tests": {"contract"},
}


def _verified_jobs(payload, run, head):
    jobs = payload["jobs"]
    if not isinstance(jobs, list) or type(payload["total_count"]) is not int or len(jobs) != payload["total_count"]:
        return False
    names = [job["name"] for job in jobs]
    ids = [job["id"] for job in jobs]
    return (
        REQUIRED_JOBS[run["name"]].issubset(names)
        and len(set(names)) == len(names)
        and len(set(ids)) == len(ids)
        and all(
            type(job["id"]) is int and job["id"] > 0
            and job["run_id"] == run["id"]
            and job["run_attempt"] == run["run_attempt"]
            and job["head_sha"] == head
            and job["workflow_name"] == run["name"]
            and job["status"] == "completed"
            and job["conclusion"] == "success"
            for job in jobs
        )
    )


def review_gate(*, fetch_task, fetch_pr, fetch_runs, fetch_base, fetch_jobs, reviewer_id,
                reviewer_prompt_sha256, executive_chat_id, head, base, pr):
    """Retrieve fresh records using executive-owned service adapters.

    fetch_task(id) returns the normalized automation task from Automations peek.
    fetch_pr(number) returns the normalized GitHub PR metadata.
    fetch_runs(head) returns raw GitHub workflow runs with explicit PR, base,
    head, event, repository and path metadata. A compact status-only response
    is insufficient. fetch_base(ref) reads the live target branch SHA via
    GitHub's ref endpoint; the PR snapshot alone can contain an older base.
    fetch_jobs(run_id, run_attempt) returns the raw attempt-specific job list\n    and total_count. Missing, skipped or mismatched jobs block the gate.\n    All adapters must raise on retrieval errors and must not cache.
    A True result is evidence validation only, never permission to merge.
    """
    def matches(snapshot):
        return (snapshot.get("number") == pr and snapshot.get("state") == "open"
                and snapshot.get("head_sha") == head
                and snapshot.get("base_sha") == base
                and snapshot.get("head_repo_full_name") == REPOSITORY
                and isinstance(snapshot.get("base"), str)
                and bool(snapshot["base"])
                and fetch_base(snapshot["base"]) == base)

    try:
        initial = fetch_pr(pr)
        if not matches(initial):
            return False
        task = fetch_task(reviewer_id)
        prompt = task.get("prompt")
        # Pin the independently configured review instructions. Do not accept
        # a claimed permission flag in the task or in a review report.
        if not isinstance(prompt, str) or hashlib.sha256(
                prompt.encode("utf-8")).hexdigest() != reviewer_prompt_sha256:
            return False
        record = recorded_review_run(task, reviewer_id=reviewer_id,
                                     executive_chat_id=executive_chat_id)
        if record is None:
            return False
        report = json.loads(record["content"])
        if not isinstance(report, dict) or report.get("run_id") != record["run_id"]:
            return False
        reviews = report.get("reviews")
        if not isinstance(reviews, list) or not all(isinstance(x, dict) for x in reviews):
            return False
        matching = [x for x in reviews if x.get("pr") == pr]
        if len(matching) != 1:
            return False
        review = matching[0]
        gates = {}
        run_ids = set()
        for run in fetch_runs(head):
            name = run.get("name")
            if name not in GATES:
                continue
            # Duplicate workflow records need human/executive reconciliation;
            # never silently select a success over another failed attempt.
            if (name in gates or run.get("status") != "completed"
                    or run.get("conclusion") != "success"
                    or run.get("head_sha") != head
                    or run.get("event") != "pull_request"
                    or run.get("repository", {}).get("full_name") != REPOSITORY
                    or run.get("path") != WORKFLOW_PATHS[name]
                    or type(run.get("id")) is not int or run["id"] <= 0
                    or run["id"] in run_ids
                    or type(run.get("run_attempt")) is not int or run["run_attempt"] <= 0):
                return False
            associated = run.get("pull_requests")
            if not isinstance(associated, list):
                return False
            links = [link for link in associated if link.get("number") == pr]
            if len(links) != 1:
                return False
            link = links[0]
            if (link.get("head", {}).get("sha") != head
                    or link.get("base", {}).get("sha") != base
                    or link.get("base", {}).get("ref") != initial["base"]):
                return False
            if not _verified_jobs(fetch_jobs(run["id"], run["run_attempt"]), run, head):
                return False
            run_ids.add(run["id"])
            gates[name] = dict(head=head, conclusion="success")
        trusted = dict(run_id=record["run_id"], head=head, base=base, pr=pr,
                       independent=True, read_only=True)
        # Here read_only refers to the pinned instruction scope, not permissions.
        return (validate_review(review, head=head, base=base, pr=pr,
                                trusted_run=trusted, gates=gates)
                and matches(final := fetch_pr(pr))
                and final["base"] == initial["base"])
    except Exception:
        # Unavailable or malformed trusted evidence must never authorize release.
        return False
