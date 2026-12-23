import copy
import unittest

from scripts.independent_review_provenance import recorded_review_run


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        chat = {"type": "chatgpt", "id": "review-chat"}
        self.task = {"id": "reviewer", "thread_mode": "new_chat", "run_details": {
            "last_run": {"id": "run-1", "recorded_status": "completed", "chat_ref": chat,
                         "started_at": "2026-12-20T13:30:00Z",
                         "completed_at": "2026-12-20T13:31:00Z"},
            "latest_result": {"run_id": "run-1", "chat_ref": chat,
                              "content_truncated": False, "is_failure_message": False,
                              "content_text": "review evidence",
                              "created_at": "2026-12-20T13:30:55Z",
                              "completed_at": "2026-12-20T13:31:00Z"}}}

    def validate(self, task):
        return recorded_review_run(task, reviewer_id="reviewer", executive_chat_id="executive",
                                   reviewer_prompt_not_before="2026-12-20T13:29:00Z")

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
                                              executive_chat_id="review-chat",
                                              reviewer_prompt_not_before="2026-12-20T13:29:00Z"))

    def test_timestamps_are_required_and_ordered(self):
        cases = (
            ("last_run", "started_at", None),
            ("last_run", "started_at", "2026-12-20T13:29:00Z"),
            ("last_run", "started_at", "2026-12-20T13:28:00Z"),
            ("last_run", "started_at", "2026-12-20T13:30:00"),
            ("last_run", "completed_at", "2026-12-20T13:30:01Z"),
            ("latest_result", "created_at", "2026-12-20T13:29:59Z"),
            ("latest_result", "created_at", "2026-12-20T13:31:01Z"),
            ("latest_result", "created_at", "invalid"),
            ("latest_result", "completed_at", "2026-12-20T13:31:01Z"),
        )
        for section, field, value in cases:
            with self.subTest(section=section, field=field, value=value):
                task = copy.deepcopy(self.task)
                task["run_details"][section][field] = value
                self.assertIsNone(self.validate(task))

    def test_cutoff_must_be_valid_and_executive_supplied(self):
        for cutoff in (None, "unknown", "2026-12-20T13:29:00", "2026-12-20T13:31:00Z"):
            with self.subTest(cutoff=cutoff):
                self.assertIsNone(recorded_review_run(
                    self.task, reviewer_id="reviewer", executive_chat_id="executive",
                    reviewer_prompt_not_before=cutoff))

    def test_equivalent_timezone_offsets_are_accepted(self):
        self.task["run_details"]["latest_result"]["completed_at"] = "2026-12-20T19:01:00+05:30"
        self.assertIsNotNone(self.validate(self.task))
