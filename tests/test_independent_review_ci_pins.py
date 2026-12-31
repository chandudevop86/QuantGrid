import unittest
from pathlib import Path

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

        workflow = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
        for name in expected:
            with self.subTest(step=name):
                self.assertEqual(workflow.count(f"- name: {name}"), 2)


if __name__ == "__main__":
    unittest.main()
