"""Fail-closed integration for directly retrieved reviewer records."""
import json

from scripts.independent_review_contract import validate_review
from scripts.independent_review_provenance import recorded_review_run


def review_gate(task, *, reviewer_id, executive_chat_id, head, base, pr, gates):
    # Caller must obtain task and gates directly from trusted services.
    try:
        record = recorded_review_run(task, reviewer_id=reviewer_id,
                                     executive_chat_id=executive_chat_id)
        if record is None:
            return False
        review = json.loads(record["content"])
        if not isinstance(review, dict):
            return False
        # Separate conversation is evidence of separation, not permission isolation.
        # Never infer tool-enforced read-only access from a model's assertion.
        if task.get("verified_read_only_scope") is not True:
            return False
        trusted = dict(run_id=record["run_id"], head=head, base=base, pr=pr,
                       independent=True, read_only=True)
        return validate_review(review, head=head, base=base, pr=pr,
                               trusted_run=trusted, gates=gates)
    except (ValueError, TypeError, AttributeError, KeyError):
        return False
