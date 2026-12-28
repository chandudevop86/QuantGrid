"""Exact-attempt evidence tests for the PostgreSQL Python matrix."""
import unittest

from scripts.release_ci_evidence import verified_jobs

HEAD = "4dc928c8577777b323fd48ba561023f79bbbaf49"
RUN_ID = 52239543744
ATTEMPT = 1
STEP = "Run real PostgreSQL concurrency and idempotency tests (no skips)"


def job(job_id, version, *, attempt=ATTEMPT, head=HEAD, conclusion="success",
        step_conclusion="success"):
    return {
        "id": job_id,
        "name": f"PostgreSQL regressions (Python {version})",
        "run_id": RUN_ID,
        "run_attempt": attempt,
        "head_sha": head,
        "workflow_name": "Isolated PostgreSQL Reservation Tests",
        "status": "completed",
        "conclusion": conclusion,
        "steps": [
            {"name": "Set up job", "number": 1, "status": "completed", "conclusion": "success"},
            {"name": STEP, "number": 6, "status": "completed", "conclusion": step_conclusion},
        ],
    }


class PostgreSQLMatrixEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.run = {"id": RUN_ID, "run_attempt": ATTEMPT,
                    "name": "Isolated PostgreSQL Reservation Tests"}
        self.jobs = [job(161545635668, "3.12"), job(161545635283, "3.14")]
        self.payload = {"total_count": 2, "jobs": self.jobs}

    def test_both_exact_runtime_jobs_and_steps_are_required(self):
        self.assertTrue(verified_jobs(self.payload, self.run, HEAD))

    def test_missing_python_314_job_is_rejected(self):
        self.payload = {"total_count": 1, "jobs": self.jobs[:1]}
        self.assertFalse(verified_jobs(self.payload, self.run, HEAD))

    def test_skipped_mandatory_postgres_step_is_rejected(self):
        self.jobs[1]["steps"][1]["conclusion"] = "skipped"
        self.assertFalse(verified_jobs(self.payload, self.run, HEAD))

    def test_failed_matrix_job_is_rejected(self):
        self.jobs[1]["conclusion"] = "failure"
        self.assertFalse(verified_jobs(self.payload, self.run, HEAD))

    def test_wrong_attempt_or_head_is_rejected(self):
        self.jobs[1]["run_attempt"] = 2
        self.assertFalse(verified_jobs(self.payload, self.run, HEAD))
        self.jobs[1]["run_attempt"] = ATTEMPT
        self.jobs[1]["head_sha"] = "f" * 40
        self.assertFalse(verified_jobs(self.payload, self.run, HEAD))

    def test_duplicate_job_ids_are_rejected(self):
        self.jobs[1]["id"] = self.jobs[0]["id"]
        self.assertFalse(verified_jobs(self.payload, self.run, HEAD))


if __name__ == "__main__":
    unittest.main()
