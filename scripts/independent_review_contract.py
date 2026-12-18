"""Fail-closed review evidence contract. Not an authentication boundary."""
import re

GATES = frozenset({"CI", "Security", "CodeQL Advanced", "Ethical Hacker Agent",
                   "AI readiness validation", "Isolated PostgreSQL Reservation Tests",
                   "Independent review contract tests"})


def validate_review(review, *, head, base, pr, trusted_run, gates):
    """trusted_run and gates MUST originate from independently retrieved run metadata.

    Never accept PR-supplied metadata as trusted provenance. This validates evidence
    structure, not the truth of model findings or authorization to merge.
    """
    if not all(isinstance(x, dict) for x in (review, trusted_run, gates)):
        return False
    if not all(isinstance(x, str) and re.fullmatch(r"[0-9a-f]{40}", x)
               for x in (head, base)):
        return False
    if type(pr) is not int or pr < 1:
        return False
    for obj in (review, trusted_run):
        if obj.get("head") != head or obj.get("base") != base or obj.get("pr") != pr:
            return False
    if trusted_run.get("independent") is not True or trusted_run.get("read_only") is not True:
        return False
    run_id = trusted_run.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip() or review.get("run_id") != run_id:
        return False
    if review.get("verdict") != "PASS" or review.get("findings") != []:
        return False
    for field in ("scope", "test_evidence", "residual_risks"):
        if not isinstance(review.get(field), str) or not review[field].strip():
            return False
    return all(isinstance(gates.get(name), dict)
               and gates[name].get("head") == head
               and gates[name].get("conclusion") == "success" for name in GATES)
