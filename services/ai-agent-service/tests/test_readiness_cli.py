import unittest
from unittest.mock import patch
import readiness_cli


class ReadinessTests(unittest.TestCase):
    def test_all_checks_pass_without_authorizing_orders(self):
        with patch.dict("os.environ", {"QUANTGRID_AI_RESEARCH_ENABLED":"false"}), patch.object(readiness_cli,"host_lock_ready",return_value=True), patch.object(readiness_cli,"models_ready",return_value=True), patch.object(readiness_cli,"redis_ready",return_value=True), patch.object(readiness_cli,"inference_ready",return_value=True), patch.object(readiness_cli,"watchdog_ready",return_value=True), patch.object(readiness_cli,"database_ready",return_value=True):
            result = readiness_cli.run_checks()
        self.assertTrue(result["preflight_passed"])
        self.assertIs(result["order_authorized"],False)

    def test_failure_is_sanitized_and_blocks_preflight(self):
        with patch.dict("os.environ", {"QUANTGRID_AI_RESEARCH_ENABLED":"true"}), patch.object(readiness_cli,"host_lock_ready",return_value=True), patch.object(readiness_cli,"models_ready",side_effect=RuntimeError("private detail")), patch.object(readiness_cli,"redis_ready",return_value=False), patch.object(readiness_cli,"inference_ready",return_value=True), patch.object(readiness_cli,"watchdog_ready",return_value=True), patch.object(readiness_cli,"database_ready",return_value=False):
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

    def test_watchdog_freshness_boundaries(self):
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        for age, expected in [(0,True),(180,True),(181,False),(-1,False)]:
            with self.subTest(age=age):
                self.assertEqual(readiness_cli.snapshot_fresh({"timestamp_utc":(now-timedelta(seconds=age)).isoformat(),"healthy":True},now),expected)
        for data in [{"timestamp_utc":now.replace(tzinfo=None).isoformat(),"healthy":True},{"timestamp_utc":now.isoformat(),"healthy":False},{"timestamp_utc":now.isoformat(),"healthy":1},{}]:
            self.assertFalse(readiness_cli.snapshot_fresh(data,now))

    def test_database_rejects_column_writes_and_membership(self):
        from unittest.mock import MagicMock
        import sys
        driver = MagicMock()
        db = driver.connect.return_value.__enter__.return_value
        for rows, expected in [
            ([(False,)*5,(False,),(False,False),(True,False,False)],True),
            ([(False,)*5,(False,),(False,False),(True,False,True)],False),
            ([(False,)*5,(True,)],False),
            ([(False,)*5,(False,),(False,True)],False),
        ]:
            db.execute.return_value.fetchone.side_effect = rows
            with patch.dict(sys.modules,{"psycopg":driver}), patch.dict("os.environ",{"TEST_DSN":"synthetic"}):
                self.assertEqual(readiness_cli.database_ready("TEST_DSN",("public.example",)),expected)

    def test_host_lock_readiness(self):
        import tempfile
        import os
        import fcntl
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "inference.lock"
            with patch.dict("os.environ", {"QUANTGRID_AI_HOST_LOCK_PATH":str(path)}):
                self.assertTrue(readiness_cli.host_lock_ready())
                with path.open("rb") as stream:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    with self.assertRaises(BlockingIOError):
                        readiness_cli.host_lock_ready()
                self.assertTrue(readiness_cli.host_lock_ready())
                path.chmod(0o644)
                self.assertFalse(readiness_cli.host_lock_ready())
                path.chmod(0o600)
                os.chmod(directory,0o755)
                self.assertFalse(readiness_cli.host_lock_ready())
