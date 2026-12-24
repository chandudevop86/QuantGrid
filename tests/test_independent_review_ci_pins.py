import unittest

from scripts.release_ci_evidence import REQUIRED_STEPS


class MandatoryRuntimePinTests(unittest.TestCase):
    def test_market_readiness_and_websocket_nodes_are_pinned_on_both_runtimes(self):
        expected = {
            "Mandatory P0 node-level regression evidence",
            "Mandatory WebSocket session revocation regression",
        }
        for job in ("Backend quality gates", "Production Python 3.14 compatibility"):
            with self.subTest(job=job):
                self.assertTrue(expected.issubset(REQUIRED_STEPS["CI"][job]))
        self.assertIn("Frontend npm audit", REQUIRED_STEPS["CI"]["Frontend build"])


if __name__ == "__main__":
    unittest.main()
