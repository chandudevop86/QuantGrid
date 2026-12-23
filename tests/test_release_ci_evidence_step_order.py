import unittest

from scripts.release_ci_evidence import _verified_steps


class VerifiedStepOrderTests(unittest.TestCase):
    def step(self, number, name):
        return {"number": number, "name": name, "status": "completed", "conclusion": "success"}

    def test_increasing_step_numbers_are_accepted(self):
        required = {"checkout", "mandatory regression"}
        job = {"steps": [self.step(1, "checkout"), self.step(4, "mandatory regression")]}
        self.assertTrue(_verified_steps(job, required))

    def test_descending_unique_step_numbers_are_rejected(self):
        required = {"first", "second", "third"}
        job = {"steps": [self.step(3, "third"), self.step(2, "second"), self.step(1, "first")]}
        self.assertFalse(_verified_steps(job, required))

    def test_non_monotonic_step_numbers_are_rejected(self):
        required = {"first", "second", "third"}
        job = {"steps": [self.step(1, "first"), self.step(3, "second"), self.step(2, "third")]}
        self.assertFalse(_verified_steps(job, required))

    def test_equal_step_numbers_are_rejected(self):
        required = {"first", "second"}
        job = {"steps": [self.step(2, "first"), self.step(2, "second")]}
        self.assertFalse(_verified_steps(job, required))


if __name__ == "__main__":
    unittest.main()
