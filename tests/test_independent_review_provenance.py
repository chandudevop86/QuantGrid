import copy
import unittest

from scripts.independent_review_provenance import recorded_review_run


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        chat = {"type": "chatgpt", "id": "review-chat"}
        self.task = {"id": "reviewer", "thread_mode": "new_chat", "run_details": {
            "last_run": {"id": "run-1", "recorded_status": "completed", "chat_ref": chat},
            "latest_result": {"run_id": "run-1", "chat_ref": chat,
                              "content_truncated": False, "is_failure_message": False,
                              "content_text": "review evidence"}}}

    def validate(self, task):
        return recorded_review_run(task, reviewer_id="reviewer", executive_chat_id="executive")

    def test_valid(self):
        self.assertEqual(self.validate(self.task)["run_id"], "run-1")

    def test_invalid_task(self):
        for key, value in (("id", "other"), ("thread_mode", "existing_chat")):
            task = copy.deepcopy(self.task)
            task[key] = value
            self.assertIsNone(self.validate(task))

    def test_invalid_result(self):
        for key, value in (("run_id", "old"), ("content_truncated", True),
                           ("is_failure_message", True), ("content_text", ""),
                           ("chat_ref", {"id": "other"})):
            task = copy.deepcopy(self.task)
            task["run_details"]["latest_result"][key] = value
            self.assertIsNone(self.validate(task))

    def test_incomplete_run(self):
        self.task["run_details"]["last_run"]["recorded_status"] = "in_progress"
        self.assertIsNone(self.validate(self.task))

    def test_same_chat(self):
        self.assertIsNone(recorded_review_run(self.task, reviewer_id="reviewer",
                                              executive_chat_id="review-chat"))
