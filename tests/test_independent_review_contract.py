import copy
import unittest

from scripts.independent_review_contract import GATES, validate_review


class ReviewContractTests(unittest.TestCase):
    def setUp(self):
        self.head, self.base = "a" * 40, "b" * 40
        self.run = dict(head=self.head, base=self.base, pr=244, run_id="review-1",
                        independent=True, read_only=True)
        self.review = dict(self.run, verdict="PASS", findings=[], scope="full patch",
                           test_evidence="four cases", residual_risks="none identified")
        self.gates = {name: dict(head=self.head, conclusion="success") for name in GATES}

    def valid(self):
        return validate_review(self.review, head=self.head, base=self.base, pr=244,
                               trusted_run=self.run, gates=self.gates)

    def test_valid(self):
        self.assertTrue(self.valid())

    def test_review_mismatch(self):
        for key, value in (("head", "c"*40), ("base", "c"*40), ("pr", 243),
                           ("run_id", "other"), ("verdict", "HOLD"),
                           ("findings", ["unresolved"]), ("scope", "")):
            with self.subTest(key=key):
                original = copy.deepcopy(self.review)
                self.review[key] = value
                self.assertFalse(self.valid())
                self.review = original

    def test_provenance(self):
        for key in ("independent", "read_only"):
            self.run[key] = False
            self.assertFalse(self.valid())
            self.run[key] = True

    def test_gate_missing_or_stale(self):
        for name in GATES:
            old = self.gates.pop(name)
            self.assertFalse(self.valid())
            self.gates[name] = dict(old, head="c"*40)
            self.assertFalse(self.valid())
            self.gates[name] = old

    def test_dedicated_contract_gate_explicitly_required(self):
        self.gates.pop("Independent review contract tests", None)
        self.assertFalse(self.valid())


class PostgreSQLMatrixEvidenceTests(unittest.TestCase):
    def setUp(self):
        from scripts.release_ci_evidence import verified_jobs
        self.verified_jobs = verified_jobs
        self.head = "4dc928c8577777b323fd48ba561023f79bbbaf49"
        self.run_id = 52239543744
        self.attempt = 1
        self.step = "Run real PostgreSQL concurrency and idempotency tests (no skips)"
        def make_job(job_id, version, *, attempt=1, head=None, conclusion="success",
                     step_conclusion="success"):
            return {
                "id": job_id,
                "name": f"PostgreSQL regressions (Python {version})",
                "run_id": self.run_id,
                "run_attempt": attempt,
                "head_sha": head or self.head,
                "workflow_name": "Isolated PostgreSQL Reservation Tests",
                "status": "completed",
                "conclusion": conclusion,
                "steps": [
                    {"name": "Set up job", "number": 1, "status": "completed", "conclusion": "success"},
                    {"name": self.step, "number": 6, "status": "completed", "conclusion": step_conclusion},
                ],
            }
        self.jobs = [make_job(161545635668, "3.12"), make_job(161545635283, "3.14")]
        self.payload = {"total_count": 2, "jobs": self.jobs}
        self.run_record = {
            "id": self.run_id,
            "run_attempt": self.attempt,
            "name": "Isolated PostgreSQL Reservation Tests",
        }

    def test_postgres_matrix_requires_both_exact_runtime_jobs(self):
        self.assertTrue(self.verified_jobs(self.payload, self.run_record, self.head))

    def test_postgres_matrix_rejects_missing_python_314(self):
        self.assertFalse(
            self.verified_jobs({"total_count": 1, "jobs": self.jobs[:1]},
                               self.run_record, self.head)
        )

    def test_postgres_matrix_rejects_skipped_mandatory_step(self):
        self.jobs[1]["steps"][1]["conclusion"] = "skipped"
        self.assertFalse(self.verified_jobs(self.payload, self.run_record, self.head))

    def test_postgres_matrix_rejects_failed_job(self):
        self.jobs[1]["conclusion"] = "failure"
        self.assertFalse(self.verified_jobs(self.payload, self.run_record, self.head))

    def test_postgres_matrix_rejects_wrong_attempt_or_head(self):
        self.jobs[1]["run_attempt"] = 2
        self.assertFalse(self.verified_jobs(self.payload, self.run_record, self.head))
        self.jobs[1]["run_attempt"] = 1
        self.jobs[1]["head_sha"] = "f" * 40
        self.assertFalse(self.verified_jobs(self.payload, self.run_record, self.head))

    def test_postgres_matrix_rejects_duplicate_job_ids(self):
        self.jobs[1]["id"] = self.jobs[0]["id"]
        self.assertFalse(self.verified_jobs(self.payload, self.run_record, self.head))
