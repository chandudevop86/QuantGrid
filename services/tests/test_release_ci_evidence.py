"""Regression tests for ordered GitHub step execution evidence."""
import unittest

from scripts.release_ci_evidence import _verified_steps


class VerifiedStepOrderTests(unittest.TestCase):
    @staticmethod
    def step(number, name):
        return {
            "name": name,
            "number": number,
            "status": "completed",
            "conclusion": "success",
        }

    def test_ascending_steps_are_accepted(self):
        self.assertTrue(
            _verified_steps(
                {"steps": [self.step(1, "Required"), self.step(2, "Optional")]},
                {"Required"},
            )
        )

    def test_descending_steps_are_rejected(self):
        self.assertFalse(
            _verified_steps(
                {
                    "steps": [
                        self.step(3, "Required"),
                        self.step(2, "Optional"),
                        self.step(1, "Later"),
                    ]
                },
                {"Required"},
            )
        )

    def test_duplicate_step_numbers_are_rejected(self):
        self.assertFalse(
            _verified_steps(
                {"steps": [self.step(1, "Required"), self.step(1, "Optional")]},
                {"Required"},
            )
        )

    def test_gaps_in_step_numbers_remain_valid_when_ordered(self):
        self.assertTrue(
            _verified_steps(
                {"steps": [self.step(1, "Required"), self.step(3, "Optional")]},
                {"Required"},
            )
        )
