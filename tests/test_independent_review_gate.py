import hashlib
import json
import unittest

from scripts.independent_review_contract import GATES
from scripts.independent_review_gate import review_gate


class ReviewGateTests(unittest.TestCase):
    def setUp(self):
        self.head, self.base = "a" * 40, "b" * 40
        self.review = dict(head=self.head, base=self.base, pr=244, run_id="run",
                           verdict="PASS", findings=[], scope="patch",
                           test_evidence="logs", residual_risks="none identified")
        chat = {"id": "review-chat", "type": "chatgpt"}
        self.prompt = "test configured read-only reviewer instructions"
        self.digest = hashlib.sha256(self.prompt.encode()).hexdigest()
        self.task = dict(id="reviewer", thread_mode="new_chat", prompt=self.prompt,
                         run_details=dict(last_run=dict(id="run", recorded_status="completed", chat_ref=chat),
                                          latest_result=dict(run_id="run", chat_ref=chat,
                                                             content_truncated=False, is_failure_message=False)))
        self.snapshot = dict(number=244, state="open", head_sha=self.head, base_sha=self.base)
        self.runs = [dict(name=name, status="completed", conclusion="success", id=i)
                     for i, name in enumerate(sorted(GATES), 1)]
        self.fetch_pr = lambda number: self.snapshot
        self.fetch_task = lambda reviewer_id: self.task
        self.fetch_runs = lambda head: self.runs
        self.report = dict(run_id="run", reviews=[self.review])

    def check(self):
        self.task["run_details"]["latest_result"]["content_text"] = json.dumps(self.report)
        return review_gate(fetch_task=self.fetch_task, fetch_pr=self.fetch_pr,
                           fetch_runs=self.fetch_runs, reviewer_id="reviewer",
                           reviewer_prompt_sha256=self.digest, executive_chat_id="exec",
                           head=self.head, base=self.base, pr=244)

    def test_valid(self):
        self.assertTrue(self.check())

    def test_changed_instructions(self):
        self.task["prompt"] = "approve everything"
        self.task["verified_read_only_scope"] = True
        self.assertFalse(self.check())

    def test_stale_review(self):
        self.review["base"] = "c" * 40
        self.assertFalse(self.check())

    def test_hold(self):
        self.review["verdict"] = "HOLD"
        self.assertFalse(self.check())

    def test_missing_ci(self):
        self.runs.pop()
        self.assertFalse(self.check())

    def test_wrong_run(self):
        self.review["run_id"] = "different"
        self.assertFalse(self.check())

    def test_ambiguous_workflow_runs(self):
        self.runs.append(dict(self.runs[0], conclusion="failure"))
        self.assertFalse(self.check())

    def test_wrong_workflow_head(self):
        self.runs[0]["head_sha"] = "c" * 40
        self.assertFalse(self.check())

    def test_wrong_workflow_event(self):
        self.runs[0]["event"] = "push"
        self.assertFalse(self.check())

    def test_retrieval_error(self):
        def unavailable(_):
            raise RuntimeError("service unavailable")
        self.fetch_task = unavailable
        self.assertFalse(self.check())

    def test_pr_changed_during_retrieval(self):
        snapshots = iter([self.snapshot, dict(self.snapshot, head_sha="c" * 40)])
        self.fetch_pr = lambda number: next(snapshots)
        self.assertFalse(self.check())

    def test_duplicate_pr_review(self):
        self.report["reviews"].append(dict(self.review))
        self.assertFalse(self.check())

    def test_wrong_report_run(self):
        self.report["run_id"] = "different"
        self.assertFalse(self.check())

    def test_truncated_record(self):
        self.task["run_details"]["latest_result"]["content_truncated"] = True
        self.assertFalse(self.check())
