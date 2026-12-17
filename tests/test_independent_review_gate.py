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
        chat = {"id": "review-chat"}
        self.task = dict(id="reviewer", thread_mode="new_chat", verified_read_only_scope=True,
                         run_details=dict(last_run=dict(id="run", recorded_status="completed", chat_ref=chat),
                                          latest_result=dict(run_id="run", chat_ref=chat,
                                                             content_truncated=False, is_failure_message=False)))
        self.gates = {name: dict(head=self.head, conclusion="success") for name in GATES}

    def check(self):
        self.task["run_details"]["latest_result"]["content_text"] = json.dumps(self.review)
        return review_gate(self.task, reviewer_id="reviewer", executive_chat_id="exec",
                           head=self.head, base=self.base, pr=244, gates=self.gates)

    def test_valid(self):
        self.assertTrue(self.check())

    def test_unverified_permissions(self):
        del self.task["verified_read_only_scope"]
        self.assertFalse(self.check())

    def test_stale_review(self):
        self.review["base"] = "c" * 40
        self.assertFalse(self.check())

    def test_hold(self):
        self.review["verdict"] = "HOLD"
        self.assertFalse(self.check())

    def test_missing_ci(self):
        self.gates.pop(next(iter(GATES)))
        self.assertFalse(self.check())

    def test_wrong_run(self):
        self.review["run_id"] = "different"
        self.assertFalse(self.check())
