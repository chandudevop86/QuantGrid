"""Executive-side evidence validation; not a permission or merge boundary.

The executive supplies trusted service adapters, never PR-provided functions or
files. A read-only instruction is not tool-enforced permission isolation.
"""
import hashlib
import json

from scripts.independent_review_contract import GATES, validate_review
from scripts.independent_review_provenance import recorded_review_run
from scripts.release_ci_evidence import (
    REPOSITORY, REQUIRED_JOBS, WORKFLOW_PATHS, verified_jobs,
)


def _review_json(content):
    # The chat renderer can serialize literal JSON inside one escape wrapper.
    # Interpret only this exact envelope, never arbitrary markup or prose.
    content = content.strip()
    if content.startswith("<escape>") and content.endswith("</escape>"):
        content = content[len("<escape>"):-len("</escape>")]

    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError("Nonstandard JSON constant")

    return json.loads(content, object_pairs_hook=unique_keys, parse_constant=reject_constant)


def review_gate(*, fetch_task, fetch_pr, fetch_runs, fetch_base, fetch_jobs, reviewer_id,
                reviewer_prompt_sha256, reviewer_prompt_not_before, executive_chat_id, head, base, pr):
    """Retrieve fresh records using executive-owned service adapters.

    fetch_task(id) returns the normalized automation task from Automations peek.
    fetch_pr(number) returns the normalized GitHub PR metadata.
    fetch_runs(head) returns raw GitHub workflow runs with explicit PR, base,
    head, event, repository and path metadata. A compact status-only response
    is insufficient. fetch_base(ref) reads the live target branch SHA via
    GitHub's ref endpoint; the PR snapshot alone can contain an older base.
    fetch_jobs(run_id, run_attempt) returns the raw attempt-specific job list
    and total_count, including mandatory step metadata. Missing or skipped
    mandatory steps and missing, skipped or mismatched jobs block the gate.
    reviewer_prompt_not_before is the executive-pinned timezone-aware ISO
    timestamp of the current instructions, independent of task-supplied metadata.
    All adapters must raise on retrieval errors and must not cache.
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
        def fetch_record():
            task = fetch_task(reviewer_id)
            prompt = task.get("prompt")
            # Pin independently configured instructions, not claimed permissions.
            if not isinstance(prompt, str) or hashlib.sha256(
                    prompt.encode("utf-8")).hexdigest() != reviewer_prompt_sha256:
                return None
            return recorded_review_run(task, reviewer_id=reviewer_id,
                                       executive_chat_id=executive_chat_id,
                                       reviewer_prompt_not_before=reviewer_prompt_not_before)

        record = fetch_record()
        if record is None:
            return False
        report = _review_json(record["content"])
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
            if not verified_jobs(fetch_jobs(run["id"], run["run_attempt"]), run, head):
                return False
            run_ids.add(run["id"])
            gates[name] = dict(head=head, conclusion="success")
        trusted = dict(run_id=record["run_id"], head=head, base=base, pr=pr,
                       independent=True, read_only=True)
        # Here read_only refers to the pinned instruction scope, not permissions.
        return (validate_review(review, head=head, base=base, pr=pr,
                                trusted_run=trusted, gates=gates)
                and fetch_record() == record
                and matches(final := fetch_pr(pr))
                and final["base"] == initial["base"])
    except Exception:
        # Unavailable or malformed trusted evidence must never authorize release.
        return False
