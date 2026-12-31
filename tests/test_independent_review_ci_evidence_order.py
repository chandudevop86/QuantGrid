import unittest

from scripts.release_ci_evidence import _verified_steps


class VerifiedStepOrderingTests(unittest.TestCase):
    @staticmethod
    def step(number):
        return {
            "name": f"optional-{number}",
            "number": number,
            "status": "completed",
            "conclusion": "success",
        }

    def test_strictly_increasing_step_numbers_are_accepted(self):
        self.assertTrue(_verified_steps(
            {"steps": [self.step(1), self.step(2), self.step(3)]}, set()
        ))

    def test_reordered_step_numbers_are_rejected(self):
        self.assertFalse(_verified_steps(
            {"steps": [self.step(1), self.step(3), self.step(2)]}, set()
        ))

    def test_duplicate_step_numbers_are_rejected(self):
        self.assertFalse(_verified_steps(
            {"steps": [self.step(1), self.step(1)]}, set()
        ))

    def test_boolean_and_non_integer_step_numbers_are_rejected(self):
        for value in (True, False, 1.5, "2", 0, -1):
            with self.subTest(value=value):
                self.assertFalse(_verified_steps(
                    {"steps": [self.step(value)]}, set()
                ))


if __name__ == "__main__":
    unittest.main()
