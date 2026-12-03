import unittest
from unittest.mock import patch
import readiness_cli


class ReadinessTests(unittest.TestCase):
    def test_all_checks_pass_without_authorizing_orders(self):
        with patch.dict("os.environ", {"QUANTGRID_AI_RESEARCH_ENABLED":"false"}), patch.object(readiness_cli,"models_ready",return_value=True), patch.object(readiness_cli,"redis_ready",return_value=True), patch.object(readiness_cli,"inference_ready",return_value=True), patch.object(readiness_cli,"watchdog_ready",return_value=True), patch.object(readiness_cli,"database_ready",return_value=True):
            result = readiness_cli.run_checks()
        self.assertTrue(result["preflight_passed"])
        self.assertIs(result["order_authorized"],False)

    def test_failure_is_sanitized_and_blocks_preflight(self):
        with patch.dict("os.environ", {"QUANTGRID_AI_RESEARCH_ENABLED":"true"}), patch.object(readiness_cli,"models_ready",side_effect=RuntimeError("private detail")), patch.object(readiness_cli,"redis_ready",return_value=False), patch.object(readiness_cli,"inference_ready",return_value=True), patch.object(readiness_cli,"watchdog_ready",return_value=True), patch.object(readiness_cli,"database_ready",return_value=False):
            result = readiness_cli.run_checks()
        self.assertFalse(result["preflight_passed"])
        self.assertNotIn("private detail",str(result))
        self.assertIs(result["order_authorized"],False)

    def test_watchdog_rejects_symlink_and_public_permissions(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "status.json"
            path.write_text("{}")
            path.chmod(0o644)
            self.assertFalse(readiness_cli.watchdog_ready(path))
            link = Path(directory) / "link"
            link.symlink_to(path)
            with self.assertRaises(OSError):
                readiness_cli.watchdog_ready(link)
