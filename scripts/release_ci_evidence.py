"""Trusted, fail-closed baseline for CI job and mandatory step metadata.

Names are pinned to reviewed workflows, not inferred from candidate output.
Extend this baseline whenever a new mandatory gate is introduced. Metadata
proves a step succeeded, not that every test inside it actually ran; the
independent reviewer must still inspect test-node logs and workflow commands.
"""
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

REQUIRED_STEPS = {
    "CI": {
        "ai-gateway": {"Offline LLM gateway tests"},
        "ai-pgvector": {"Isolated vector database integration"},
        "Backend quality gates": {
            "Mandatory cross-process Redis regression", "Ruff lint",
            "Python syntax check", "Security scan", "Dependency audit",
            "Block checked-in secrets/default credentials", "Production config guard",
            "Mandatory P0 node-level regression evidence", "Mandatory Dhan quote segment isolation nodes", "Mandatory WebSocket session revocation regression", "Pytest with coverage",
            "Option paper execution regressions", "Mandatory NIFTY concurrent paper replay",
            "Backtest positive-trade parity",
        },
        "Production Python 3.14 compatibility": {
            "Mandatory PostgreSQL table identifier regressions (Python 3.14)",
            "Mandatory P0 node-level regression evidence", "Mandatory Dhan quote segment isolation nodes",
            "Mandatory WebSocket session revocation regression", "Production runtime regression tests",
        },
        "Frontend build": {"Frontend unit tests", "Frontend accessibility tests",
                           "Frontend build", "Frontend Playwright smoke tests"},
        "Docker build validation": {"Validate infrastructure docker compose config",
                                    "Validate app docker compose config"},
        "Terraform validation": {"Terraform fmt", "Terraform init", "Terraform validate"},
    },
    "Security": {
        "DevSecOps security gates": {
            "Secret scanning", "Dependency scanning", "Static application security scan",
            "Block checked-in secrets and default credentials", "Unit tests",
            "Backtest positive-trade parity", "Terraform fmt", "Terraform init",
            "Terraform validate", "Terraform security scan", "Kubernetes manifest scan",
            "Docker image vulnerability scan",
        },
    },
    "CodeQL Advanced": {
        "Analyze (python)": {"Initialize CodeQL", "Perform CodeQL Analysis"},
        "Analyze (javascript-typescript)": {"Initialize CodeQL", "Perform CodeQL Analysis"},
    },
    "Ethical Hacker Agent": {"defensive-scan": {
        "Scan repository without external requests", "Upload findings for review",
    }},
    "AI readiness validation": {"readiness": {
        "Run python -m unittest discover -s tests -p test_readiness_cli.py",
        "Run python -m unittest discover -s tests -p test_redis_lease_integration.py",
        "Run python -m unittest discover -s tests -p test_postgres_readiness_integration.py",
        "Run python -c 'from readiness_cli import redis_ready; assert redis_ready()'",
    }},
    "Isolated PostgreSQL Reservation Tests": {"postgres-reservations": {
        "Run real PostgreSQL concurrency and idempotency tests (no skips)",
    }},
    "Independent review contract tests": {"contract": {
        "Run python -m unittest discover -s tests -p 'test_independent_review_*.py'",
    }},
}
REQUIRED_JOBS = {workflow: set(jobs) for workflow, jobs in REQUIRED_STEPS.items()}


def _verified_steps(job, required):
    steps = job.get("steps")
    if not isinstance(steps, list) or not steps:
        return False
    seen_numbers = set()
    seen_required = set()
    previous_number = 0
    for step in steps:
        name = step["name"]
        number = step["number"]
        if (not isinstance(name, str) or not name.strip()
                or type(number) is not int or number <= previous_number
                or number in seen_numbers):
            return False
        seen_numbers.add(number)
        previous_number = number
        # A successful job must not mask incomplete or failed step metadata.
        # Optional steps may be skipped (for example CodeQL's manual build).
        if step["status"] != "completed" or step["conclusion"] not in {"success", "skipped"}:
            return False
        # Also never accept a newly reported mandatory step that was skipped,
        # even before its name is added to the pinned baseline.
        if name in required or name.startswith("Mandatory "):
            if name in seen_required or step["conclusion"] != "success":
                return False
            seen_required.add(name)
    return required.issubset(seen_required)


def verified_jobs(payload, run, head):
    """Validate a complete, exact-attempt GitHub jobs response including steps."""
    try:
        jobs = payload["jobs"]
        if (not isinstance(jobs, list) or type(payload["total_count"]) is not int
                or len(jobs) != payload["total_count"]):
            return False
        required = REQUIRED_STEPS[run["name"]]
        names = [job["name"] for job in jobs]
        ids = [job["id"] for job in jobs]
        return (
            set(required).issubset(names)
            and len(set(names)) == len(names)
            and len(set(ids)) == len(ids)
            and all(
                isinstance(job["name"], str) and bool(job["name"].strip())
                and type(job["id"]) is int and job["id"] > 0
                and type(job["run_id"]) is int and job["run_id"] == run["id"]
                and type(job["run_attempt"]) is int and job["run_attempt"] == run["run_attempt"]
                and job["head_sha"] == head
                and job["workflow_name"] == run["name"]
                and job["status"] == "completed"
                and job["conclusion"] == "success"
                and _verified_steps(job, required.get(job["name"], set()))
                for job in jobs
            )
        )
    except (KeyError, TypeError, AttributeError, ValueError):
        return False
