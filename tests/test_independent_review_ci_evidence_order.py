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


class MandatoryCiEvidenceTests(unittest.TestCase):
    def test_backend_requires_p0_and_websocket_steps(self):
        from scripts.release_ci_evidence import REQUIRED_STEPS

        required = REQUIRED_STEPS["CI"]["Backend quality gates"]
        self.assertIn("Mandatory P0 node-level regression evidence", required)
        self.assertIn("Mandatory WebSocket session revocation regression", required)

    def test_python314_requires_p0_and_websocket_steps(self):
        from scripts.release_ci_evidence import REQUIRED_STEPS

        required = REQUIRED_STEPS["CI"]["Production Python 3.14 compatibility"]
        self.assertIn("Mandatory P0 node-level regression evidence", required)
        self.assertIn("Mandatory WebSocket session revocation regression", required)

    def test_missing_required_step_is_rejected(self):
        from scripts.release_ci_evidence import REQUIRED_STEPS

        required = REQUIRED_STEPS["CI"]["Backend quality gates"]
        steps = [
            {
                "name": name,
                "number": number,
                "status": "completed",
                "conclusion": "success",
            }
            for number, name in enumerate(sorted(required), start=1)
        ]

        for missing in required:
            with self.subTest(missing=missing):
                remaining = [step for step in steps if step["name"] != missing]
                self.assertFalse(_verified_steps({"steps": remaining}, required))


if __name__ == "__main__":
    unittest.main()
