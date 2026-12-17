"""Executive-side evidence validation; not a permission or merge boundary.

The executive supplies trusted service adapters, never PR-provided functions or
files. A read-only instruction is not tool-enforced permission isolation.
"""
import hashlib
import json

from scripts.independent_review_contract import GATES, validate_review
from scripts.independent_review_provenance import recorded_review_run


def review_gate(*, fetch_task, fetch_pr, fetch_runs, reviewer_id,
                reviewer_prompt_sha256, executive_chat_id, head, base, pr):
    """Retrieve fresh records using executive-owned service adapters.

    fetch_task(id) returns the normalized automation task from Automations peek.
    fetch_pr(number) returns the normalized GitHub PR metadata.
    fetch_runs(head) queries GitHub workflow runs for that exact head and
    pull_request event. The connector may omit head/event in its response.
    All three adapters must raise on retrieval errors and must not cache.
    A True result is evidence validation only, never permission to merge.
    """
    def matches(snapshot):
        return (snapshot.get("number") == pr and snapshot.get("state") == "open"
                and snapshot.get("head_sha") == head
                and snapshot.get("base_sha") == base)

    try:
        if not matches(fetch_pr(pr)):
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
        for run in fetch_runs(head):
            name = run.get("name")
            if name not in GATES:
                continue
            # Duplicate workflow records need human/executive reconciliation;
            # never silently select a success over another failed attempt.
            if (name in gates or run.get("status") != "completed"
                    or run.get("conclusion") != "success"
                    or run.get("head_sha", head) != head
                    or run.get("event", "pull_request") != "pull_request"
                    or type(run.get("id")) is not int or run["id"] <= 0):
                return False
            gates[name] = dict(head=head, conclusion="success")
        trusted = dict(run_id=record["run_id"], head=head, base=base, pr=pr,
                       independent=True, read_only=True)
        # Here read_only refers to the pinned instruction scope, not permissions.
        return (validate_review(review, head=head, base=base, pr=pr,
                                trusted_run=trusted, gates=gates)
                and matches(fetch_pr(pr)))
    except Exception:
        # Unavailable or malformed trusted evidence must never authorize release.
        return False
